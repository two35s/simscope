from __future__ import annotations

import ctypes
import threading
import time
from pathlib import Path

from simscope.modem.at import AtError, AtInterface, final_result, is_allowed_at_command, redact_text
from simscope.usb.models import DeviceSummary

DEFAULT_LIBUSB_PATH = Path("/usr/local/opt/libusb/lib/libusb-1.0.dylib")
N_IN_URB = 4
IN_BUFLEN = 4096


class _Timeval(ctypes.Structure):
    _fields_ = [("tv_sec", ctypes.c_long), ("tv_usec", ctypes.c_long)]


_TRANSFER_CB = ctypes.CFUNCTYPE(None, ctypes.c_void_p)


class _LibusbTransfer(ctypes.Structure):
    _fields_ = [
        ("dev_handle", ctypes.c_void_p),
        ("flags", ctypes.c_uint8),
        ("endpoint", ctypes.c_ubyte),
        ("type", ctypes.c_ubyte),
        ("timeout", ctypes.c_uint),
        ("status", ctypes.c_int),
        ("length", ctypes.c_int),
        ("actual_length", ctypes.c_int),
        ("callback", _TRANSFER_CB),
        ("user_data", ctypes.c_void_p),
        ("buffer", ctypes.POINTER(ctypes.c_ubyte)),
        ("num_iso_packets", ctypes.c_int),
    ]


def _load_libusb(lib_path: Path = DEFAULT_LIBUSB_PATH) -> ctypes.CDLL:
    if not lib_path.is_file():
        raise AtError(f"libusb library not found at {lib_path}")
    lib = ctypes.CDLL(str(lib_path))
    lib.libusb_init.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
    lib.libusb_exit.argtypes = [ctypes.c_void_p]
    lib.libusb_open_device_with_vid_pid.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_uint16]
    lib.libusb_open_device_with_vid_pid.restype = ctypes.c_void_p
    lib.libusb_close.argtypes = [ctypes.c_void_p]
    lib.libusb_claim_interface.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.libusb_release_interface.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.libusb_set_interface_alt_setting.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
    lib.libusb_alloc_transfer.argtypes = [ctypes.c_int]
    lib.libusb_alloc_transfer.restype = ctypes.POINTER(_LibusbTransfer)
    lib.libusb_free_transfer.argtypes = [ctypes.POINTER(_LibusbTransfer)]
    lib.libusb_submit_transfer.argtypes = [ctypes.POINTER(_LibusbTransfer)]
    lib.libusb_cancel_transfer.argtypes = [ctypes.POINTER(_LibusbTransfer)]
    lib.libusb_handle_events_timeout_completed.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_Timeval),
        ctypes.POINTER(ctypes.c_int),
    ]
    lib.libusb_bulk_transfer.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ubyte,
        ctypes.POINTER(ctypes.c_ubyte),
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_int),
        ctypes.c_uint,
    ]
    return lib


class AsyncLibusbAtTransport:
    """User-space async libusb bulk transport modeled on usb-wwan (4 concurrent IN URBs).

    Does not send CDC ACM SET_CONTROL_LINE_STATE to vendor-specific FF/FF/FF interfaces.
    """

    def __init__(
        self,
        summary: DeviceSummary,
        interface: AtInterface,
        *,
        timeout_ms: int = 2000,
        lib_path: Path = DEFAULT_LIBUSB_PATH,
    ) -> None:
        self._summary = summary
        self._interface = interface
        self._timeout_ms = timeout_ms
        self._lib_path = lib_path
        self._lib: ctypes.CDLL | None = None
        self._ctx: ctypes.c_void_p | None = None
        self._handle: int | None = None
        self._running = False
        self._active_urbs = 0
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._rx_buf = bytearray()
        self._xfers: list = []
        self._bufs: list = []
        self._cb_ref = None
        self._thread: threading.Thread | None = None

    def __enter__(self) -> AsyncLibusbAtTransport:
        lib = _load_libusb(self._lib_path)
        ctx = ctypes.c_void_p()
        if lib.libusb_init(ctypes.byref(ctx)) != 0:
            raise AtError("libusb_init failed")
        handle = lib.libusb_open_device_with_vid_pid(ctx, self._summary.vendor_id, self._summary.product_id)
        if not handle:
            lib.libusb_exit(ctx)
            raise AtError(f"could not open {self._summary.vendor_id:04x}:{self._summary.product_id:04x}")
        if_num = self._interface.interface_number
        if lib.libusb_claim_interface(handle, if_num) != 0:
            lib.libusb_close(handle)
            lib.libusb_exit(ctx)
            raise AtError(f"could not claim interface {if_num}")
        lib.libusb_set_interface_alt_setting(handle, if_num, 0)

        self._lib = lib
        self._ctx = ctx
        self._handle = handle
        self._running = True
        self._active_urbs = 0

        @_TRANSFER_CB
        def _on_in(xfer_ptr):
            xfer = ctypes.cast(xfer_ptr, ctypes.POINTER(_LibusbTransfer)).contents
            with self._cond:
                if xfer.status == 0 and xfer.actual_length > 0:
                    self._rx_buf.extend(bytes(xfer.buffer[: xfer.actual_length]))
                    self._cond.notify_all()
                if self._running and xfer.status != 3:
                    rc = lib.libusb_submit_transfer(ctypes.cast(xfer_ptr, ctypes.POINTER(_LibusbTransfer)))
                    if rc != 0:
                        self._active_urbs -= 1
                        self._cond.notify_all()
                else:
                    self._active_urbs -= 1
                    self._cond.notify_all()

        self._cb_ref = _on_in
        for _ in range(N_IN_URB):
            buf = (ctypes.c_ubyte * IN_BUFLEN)()
            self._bufs.append(buf)
            xfer = lib.libusb_alloc_transfer(0)
            xfer.contents.dev_handle = handle
            xfer.contents.flags = 0
            xfer.contents.endpoint = self._interface.endpoint_in
            xfer.contents.type = 2
            xfer.contents.timeout = 0
            xfer.contents.length = IN_BUFLEN
            xfer.contents.callback = _on_in
            xfer.contents.buffer = buf
            self._xfers.append(xfer)
            if lib.libusb_submit_transfer(xfer) == 0:
                self._active_urbs += 1

        def _event_loop():
            tv = _Timeval(0, 50000)
            while self._running or self._active_urbs > 0:
                lib.libusb_handle_events_timeout_completed(ctx, ctypes.byref(tv), None)

        self._thread = threading.Thread(target=_event_loop, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc_info) -> None:
        lib = self._lib
        if lib is None:
            return
        self._running = False
        for xfer in self._xfers:
            lib.libusb_cancel_transfer(xfer)
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        for xfer in self._xfers:
            lib.libusb_free_transfer(xfer)
        self._xfers.clear()
        self._bufs.clear()
        if self._handle is not None:
            lib.libusb_release_interface(self._handle, self._interface.interface_number)
            lib.libusb_close(self._handle)
        if self._ctx is not None:
            lib.libusb_exit(self._ctx)
        self._handle = None
        self._ctx = None
        self._lib = None

    def exchange(self, command: str) -> str:
        if not is_allowed_at_command(command):
            raise AtError(f"command is not in the read-only allowlist: {command!r}")
        if self._lib is None or self._handle is None:
            raise AtError("AsyncLibusbAtTransport is not open")

        with self._cond:
            self._rx_buf.clear()

        payload = (command + "\r").encode("ascii")
        out_buf = (ctypes.c_ubyte * len(payload))(*payload)
        actual = ctypes.c_int()
        rc = self._lib.libusb_bulk_transfer(
            self._handle,
            self._interface.endpoint_out,
            out_buf,
            len(payload),
            ctypes.byref(actual),
            self._timeout_ms,
        )
        if rc != 0:
            raise AtError(f"bulk OUT write failed (libusb rc={rc})")

        deadline = time.monotonic() + self._timeout_ms / 1000.0
        with self._cond:
            while True:
                text = self._rx_buf.decode("ascii", errors="replace")
                if final_result(text) is not None:
                    return text
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    if self._rx_buf:
                        raise AtError(f"timeout waiting for final result; partial={redact_text(text, command)}")
                    raise AtError(f"timeout waiting for response to {command}")
                self._cond.wait(timeout=remaining)
