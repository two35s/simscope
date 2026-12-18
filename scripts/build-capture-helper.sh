#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
mkdir -p simscope/native/bin
clang -arch x86_64 -O2 -fobjc-arc \
    -framework Foundation -framework IOKit -framework IOUSBHost \
    -o simscope/native/bin/usb_capture_switch \
    simscope/native/usb_capture_switch.m
clang -arch x86_64 -O2 -fobjc-arc \
    -framework Foundation -framework IOKit -framework IOUSBHost \
    -o simscope/native/bin/usb_interface_send \
    simscope/native/usb_interface_send.m
echo "built simscope/native/bin/usb_capture_switch and simscope/native/bin/usb_interface_send"
