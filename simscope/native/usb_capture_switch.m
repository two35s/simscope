// SIMScope privileged capture helper for the documented Huawei 12d1:1446
// ZeroCD profile. Runs as root; no entitlement or kext is required.
//
// macOS requires the IOUSBHostInterface/pipe work to happen in the console
// user's session, while DeviceCapture requires root. So this helper captures
// and validates the device, then runs the sibling usb_interface_send helper in
// the console session via launchctl asuser. It always surrenders the capture
// after a send attempt and prints one JSON result. The caller must verify the
// new USB device separately; a returned transfer is not proof of a switch.

#import <Foundation/Foundation.h>
#import <IOUSBHost/IOUSBHost.h>
#import <IOKit/IOKitLib.h>
#import <IOKit/usb/AppleUSBDefinitions.h>
#import <libgen.h>
#import <limits.h>
#import <stdio.h>
#import <string.h>
#import <sys/stat.h>
#import <unistd.h>

static const uint16_t kHuaweiVendorId = 0x12D1;
static const uint16_t kZeroCdProductId = 0x1446;
static const uint8_t kMessage[31] = {
    0x55, 0x53, 0x42, 0x43, 0x12, 0x34, 0x56, 0x78,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x11,
    0x06, 0x20, 0x00, 0x00, 0x01, 0x01, 0x00, 0x01,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
};

static void emit(NSDictionary *object)
{
    NSError *error = nil;
    NSData *data = [NSJSONSerialization dataWithJSONObject:object options:0 error:&error];
    if (!data) {
        printf("{\"result\":\"error\",\"stage\":\"json\",\"error\":\"failed to serialize result\"}\n");
        fflush(stdout);
        return;
    }
    fwrite(data.bytes, 1, data.length, stdout);
    fputc('\n', stdout);
    fflush(stdout);
}

static NSString *describeError(NSError *error)
{
    if (!error) return @"unknown error";
    return [NSString stringWithFormat:@"%@ (domain=%@ code=%ld)", error.localizedDescription, error.domain, (long)error.code];
}

static io_service_t findZeroCdDevice(void)
{
    CFMutableDictionaryRef matching = IOServiceMatching("IOUSBHostDevice");
    if (!matching) return 0;
    int vendor = kHuaweiVendorId;
    int product = kZeroCdProductId;
    CFNumberRef vendorNumber = CFNumberCreate(kCFAllocatorDefault, kCFNumberIntType, &vendor);
    CFNumberRef productNumber = CFNumberCreate(kCFAllocatorDefault, kCFNumberIntType, &product);
    CFDictionarySetValue(matching, CFSTR("idVendor"), vendorNumber);
    CFDictionarySetValue(matching, CFSTR("idProduct"), productNumber);
    CFRelease(vendorNumber);
    CFRelease(productNumber);

    io_iterator_t iterator = 0;
    if (IOServiceGetMatchingServices(kIOMainPortDefault, matching, &iterator) != KERN_SUCCESS) return 0;
    io_service_t service = IOIteratorNext(iterator);
    IOObjectRelease(iterator);
    return service;
}

static NSString *validateProfile(const IOUSBDeviceDescriptor *deviceDesc, const IOUSBConfigurationDescriptor *configDesc)
{
    if (!deviceDesc) return @"missing device descriptor after capture";
    if (deviceDesc->bLength != 18 || deviceDesc->bDescriptorType != 0x01) return @"invalid device descriptor";
    if (deviceDesc->idVendor != kHuaweiVendorId || deviceDesc->idProduct != kZeroCdProductId) {
        return [NSString stringWithFormat:@"unexpected VID/PID %04x:%04x", deviceDesc->idVendor, deviceDesc->idProduct];
    }
    if (deviceDesc->bNumConfigurations != 1) return @"expected exactly one configuration";
    if (!configDesc) return @"missing active configuration descriptor";
    if (configDesc->bLength != 9 || configDesc->bDescriptorType != 0x02) return @"invalid configuration descriptor";
    if (configDesc->bConfigurationValue != 1) return @"active configuration is not 1";
    if (configDesc->bNumInterfaces != 2) return @"profile requires exactly two interfaces";
    if (configDesc->wTotalLength < 55) return @"configuration descriptor too short for profile";

    const uint8_t *raw = (const uint8_t *)configDesc;
    NSUInteger total = configDesc->wTotalLength;
    NSUInteger offset = configDesc->bLength;
    int interfaceCount = 0;
    int endpointCount[2] = {0, 0};
    int bulkOut[2] = {-1, -1};
    int bulkIn[2] = {-1, -1};
    int current = -1;

    while (offset + 2 <= total) {
        uint8_t length = raw[offset];
        uint8_t type = raw[offset + 1];
        if (length < 2 || offset + length > total) return @"malformed descriptor chain in active configuration";
        if (type == 0x04) {
            if (length < 9) return @"short interface descriptor";
            if (raw[offset + 2] != interfaceCount || interfaceCount >= 2) return @"unexpected interface number";
            if (raw[offset + 3] != 0) return @"unexpected alternate setting";
            if (raw[offset + 5] != 0x08 || raw[offset + 6] != 0x06 || raw[offset + 7] != 0x50) {
                return @"interface is not Mass Storage 08/06/50";
            }
            if (raw[offset + 4] != 2) return @"interface does not declare two endpoints";
            current = interfaceCount;
            interfaceCount++;
        } else if (type == 0x05) {
            if (length < 7) return @"short endpoint descriptor";
            if (current < 0) return @"endpoint before interface";
            if ((raw[offset + 3] & 0x03) != 0x02) return @"endpoint is not bulk";
            unsigned int maxPacket = (unsigned int)(raw[offset + 4] | (raw[offset + 5] << 8)) & 0x07FF;
            if (maxPacket != 512) return @"bulk endpoint max packet size is not 512";
            uint8_t address = raw[offset + 2];
            if (address & 0x80) {
                if (bulkIn[current] != -1) return @"duplicate bulk IN endpoint";
                bulkIn[current] = address;
            } else {
                if (bulkOut[current] != -1) return @"duplicate bulk OUT endpoint";
                bulkOut[current] = address;
            }
            endpointCount[current]++;
        }
        offset += length;
    }

    if (interfaceCount != 2) return @"configuration does not contain two interfaces";
    for (int i = 0; i < 2; i++) {
        if (endpointCount[i] != 2) return @"each interface must contain exactly two endpoints";
    }
    if (!(bulkOut[0] == 0x01 && bulkIn[0] == 0x81 && bulkOut[1] == 0x02 && bulkIn[1] == 0x82)) {
        return @"endpoint layout does not match the documented ZeroCD profile";
    }
    return nil;
}

static NSString *senderPathForSelf(void)
{
    char resolved[PATH_MAX];
    NSString *argv0 = [NSProcessInfo processInfo].arguments.firstObject;
    if (!argv0 || !realpath(argv0.UTF8String, resolved)) return nil;
    return [NSString stringWithFormat:@"%s/usb_interface_send", dirname(resolved)];
}

static NSDictionary *parseLastJSON(NSString *text)
{
    NSArray<NSString *> *lines = [text componentsSeparatedByCharactersInSet:[NSCharacterSet newlineCharacterSet]];
    for (NSString *line in [lines reverseObjectEnumerator]) {
        NSString *trimmed = [line stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceCharacterSet]];
        if (![trimmed hasPrefix:@"{"]) continue;
        NSData *data = [trimmed dataUsingEncoding:NSUTF8StringEncoding];
        id object = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
        if ([object isKindOfClass:[NSDictionary class]] && object[@"result"]) return object;
    }
    return nil;
}

static NSDictionary *runSender(NSString *senderPath, uid_t consoleUid, NSString **rawOutput)
{
    NSTask *task = [[NSTask alloc] init];
    task.launchPath = @"/bin/launchctl";
    task.arguments = @[
        @"asuser",
        [NSString stringWithFormat:@"%u", (unsigned)consoleUid],
        senderPath,
    ];
    NSPipe *pipe = [NSPipe pipe];
    task.standardOutput = pipe;
    task.standardError = pipe;

    @try {
        [task launch];
        [task waitUntilExit];
    } @catch (NSException *exception) {
        return @{@"result": @"error", @"stage": @"sender_launch", @"error": exception.reason ?: @"launch exception"};
    }

    NSData *data = [[pipe fileHandleForReading] readDataToEndOfFile];
    NSString *text = [[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding] ?: @"";
    if (rawOutput) *rawOutput = text;
    NSDictionary *parsed = parseLastJSON(text);
    if (parsed) return parsed;
    return @{
        @"result": @"error",
        @"stage": @"sender_output",
        @"error": text.length ? text : @"no output from interface sender",
        @"exit_code": @(task.terminationStatus),
    };
}

int main(void)
{
    @autoreleasepool {
        io_service_t service = findZeroCdDevice();
        if (!service) {
            emit(@{@"result": @"error", @"stage": @"find", @"capture_acquired": @NO,
                   @"error": @"Huawei 12d1:1446 device not found"});
            return 0;
        }

        NSError *error = nil;
        IOUSBHostDevice *device = nil;
        @try {
            device = [[IOUSBHostDevice alloc] initWithIOService:service
                                                         options:IOUSBHostObjectInitOptionsDeviceCapture
                                                           queue:nil
                                                           error:&error
                                                 interestHandler:nil];
        } @catch (NSException *exception) {
            emit(@{@"result": @"error", @"stage": @"capture", @"capture_acquired": @NO,
                   @"error": exception.reason ?: @"capture raised an exception"});
            IOObjectRelease(service);
            return 0;
        }
        if (!device) {
            emit(@{@"result": @"error", @"stage": @"capture", @"capture_acquired": @NO,
                   @"error": describeError(error)});
            IOObjectRelease(service);
            return 0;
        }

        NSMutableDictionary *result = [@{
            @"capture_acquired": @YES,
            @"profile": @"huawei-zerocd-12d1-1446",
            @"message_hex": @"55534243123456780000000000000011062000000101000100000000000000",
        } mutableCopy];
        BOOL transferAttempted = NO;

        NSString *profileError = validateProfile(device.deviceDescriptor, device.configurationDescriptor);
        if (profileError) {
            result[@"result"] = @"error";
            result[@"stage"] = @"validation";
            result[@"error"] = profileError;
        } else {
            // Keep the mass-storage driver from reattaching while the console-session
            // helper opens interface 0 and performs the fixed bulk transfer.
            NSError *configError = nil;
            BOOL configured = [device configureWithValue:1 matchInterfaces:NO error:&configError];
            result[@"configured_without_matching"] = @(configured);
            if (!configured && configError) result[@"configure_error"] = describeError(configError);
            usleep(100000);

            struct stat consoleStat;
            if (stat("/dev/console", &consoleStat) != 0 || consoleStat.st_uid == 0) {
                result[@"result"] = @"error";
                result[@"stage"] = @"console_user";
                result[@"error"] = @"could not determine the console user from /dev/console";
            } else {
                NSString *senderPath = senderPathForSelf();
                if (!senderPath || ![[NSFileManager defaultManager] isExecutableFileAtPath:senderPath]) {
                    result[@"result"] = @"error";
                    result[@"stage"] = @"sender_path";
                    result[@"error"] = [NSString stringWithFormat:@"interface sender missing or not executable: %@", senderPath ?: @"(unknown)"];
                } else {
                    NSString *rawSenderOutput = nil;
                    NSDictionary *sendResult = runSender(senderPath, consoleStat.st_uid, &rawSenderOutput);
                    [result addEntriesFromDictionary:sendResult];
                    result[@"capture_acquired"] = @YES;
                    result[@"profile"] = @"huawei-zerocd-12d1-1446";
                    result[@"message_hex"] = @"55534243123456780000000000000011062000000101000100000000000000";
                    result[@"console_uid"] = @(consoleStat.st_uid);
                    result[@"sender_path"] = senderPath;
                    transferAttempted = [sendResult[@"transfer_attempted"] boolValue];
                }
            }
        }

        BOOL surrendered = NO;
        if (transferAttempted) {
            [device destroyWithOptions:IOUSBHostObjectDestroyOptionsDeviceSurrender];
            surrendered = YES;
        } else {
            [device destroy];
        }
        device = nil;
        result[@"capture_released"] = @YES;
        result[@"surrendered"] = @(surrendered);
        emit(result);
        IOObjectRelease(service);
        return 0;
    }
}
