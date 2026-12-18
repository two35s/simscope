// SIMScope unprivileged interface sender. It must run in the console user's
// session while usb_capture_switch (root) holds IOUSBHost DeviceCapture.
// It opens interface 0, validates Mass Storage 08/06/50, sends the fixed
// 31-byte HuaweiNewMode CBW on bulk OUT 0x01, and prints one JSON result.
// It never resets or releases the device; the root capture helper owns that.

#import <Foundation/Foundation.h>
#import <IOUSBHost/IOUSBHost.h>
#import <IOKit/IOKitLib.h>
#import <IOKit/usb/AppleUSBDefinitions.h>
#import <stdio.h>
#import <string.h>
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

static io_service_t findInterfaceService(io_service_t deviceService, int wantedNumber)
{
    io_iterator_t iterator = 0;
    if (IORegistryEntryGetChildIterator(deviceService, kIOServicePlane, &iterator) != KERN_SUCCESS) return 0;
    io_service_t child = 0;
    io_service_t found = 0;
    while ((child = IOIteratorNext(iterator))) {
        if (IOObjectConformsTo(child, "IOUSBHostInterface")) {
            int number = -1;
            CFTypeRef value = IORegistryEntryCreateCFProperty(child, CFSTR("bInterfaceNumber"), kCFAllocatorDefault, 0);
            if (value) {
                if (CFGetTypeID(value) == CFNumberGetTypeID()) {
                    CFNumberGetValue((CFNumberRef)value, kCFNumberIntType, &number);
                }
                CFRelease(value);
            }
            if (number == wantedNumber) {
                found = child;
                break;
            }
        }
        IOObjectRelease(child);
    }
    IOObjectRelease(iterator);
    return found;
}

int main(void)
{
    @autoreleasepool {
        io_service_t service = findZeroCdDevice();
        if (!service) {
            emit(@{@"result": @"error", @"stage": @"find", @"transfer_attempted": @NO,
                   @"error": @"Huawei 12d1:1446 device not found"});
            return 0;
        }

        IOUSBHostInterface *interface = nil;
        NSError *error = nil;
        NSString *lastInterfaceError = @"interface 0 not found";
        for (int attempt = 0; attempt < 50 && !interface; attempt++) {
            io_service_t interfaceService = findInterfaceService(service, 0);
            if (!interfaceService) {
                usleep(100000);
                continue;
            }
            @try {
                interface = [[IOUSBHostInterface alloc] initWithIOService:interfaceService
                                                                  options:IOUSBHostObjectInitOptionsNone
                                                                    queue:nil
                                                                    error:&error
                                                          interestHandler:nil];
            } @catch (NSException *exception) {
                interface = nil;
                lastInterfaceError = exception.reason ?: @"interface init raised an exception";
            }
            IOObjectRelease(interfaceService);
            if (!interface) {
                lastInterfaceError = describeError(error);
                usleep(100000);
            }
        }
        if (!interface) {
            emit(@{@"result": @"error", @"stage": @"interface", @"transfer_attempted": @NO,
                   @"error": lastInterfaceError});
            IOObjectRelease(service);
            return 0;
        }

        const IOUSBInterfaceDescriptor *idesc = interface.interfaceDescriptor;
        if (!idesc || idesc->bInterfaceNumber != 0 || idesc->bInterfaceClass != 0x08 ||
            idesc->bInterfaceSubClass != 0x06 || idesc->bInterfaceProtocol != 0x50) {
            emit(@{@"result": @"error", @"stage": @"interface", @"transfer_attempted": @NO,
                   @"error": @"opened interface 0 does not match Mass Storage 08/06/50"});
            [interface destroy];
            IOObjectRelease(service);
            return 0;
        }

        IOUSBHostPipe *pipe = [interface copyPipeWithAddress:0x01 error:&error];
        if (!pipe) {
            emit(@{@"result": @"error", @"stage": @"pipe", @"transfer_attempted": @NO,
                   @"error": describeError(error)});
            [interface destroy];
            IOObjectRelease(service);
            return 0;
        }

        NSMutableData *payload = [NSMutableData dataWithBytes:kMessage length:sizeof(kMessage)];
        NSUInteger sent = 0;
        NSError *sendError = nil;
        BOOL sendOK = [pipe sendIORequestWithData:payload
                                 bytesTransferred:&sent
                                completionTimeout:2.0
                                            error:&sendError];
        NSMutableDictionary *result = [@{
            @"result": sendOK ? @"message_sent" : @"message_attempted",
            @"stage": @"send",
            @"transfer_attempted": @YES,
            @"send_ok": @(sendOK),
            @"bytes_transferred": @(sent),
            @"interface": @0,
            @"endpoint_out": @"0x01",
            @"message_hex": @"55534243123456780000000000000011062000000101000100000000000000",
            @"profile": @"huawei-zerocd-12d1-1446",
        } mutableCopy];
        if (sendError) result[@"error"] = describeError(sendError);
        emit(result);

        pipe = nil;
        [interface destroy];
        IOObjectRelease(service);
        return 0;
    }
}
