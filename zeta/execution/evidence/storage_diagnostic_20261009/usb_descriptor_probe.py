import ctypes as c, json, datetime, pathlib, time
lib=c.CDLL('/opt/homebrew/lib/libusb-1.0.dylib')
lib.libusb_init.argtypes=[c.POINTER(c.c_void_p)];lib.libusb_init.restype=c.c_int
lib.libusb_get_device_list.argtypes=[c.c_void_p,c.POINTER(c.POINTER(c.c_void_p))];lib.libusb_get_device_list.restype=c.c_ssize_t
lib.libusb_get_device_descriptor.argtypes=[c.c_void_p,c.c_void_p];lib.libusb_get_device_descriptor.restype=c.c_int
lib.libusb_open.argtypes=[c.c_void_p,c.POINTER(c.c_void_p)];lib.libusb_open.restype=c.c_int
lib.libusb_control_transfer.argtypes=[c.c_void_p,c.c_uint8,c.c_uint8,c.c_uint16,c.c_uint16,c.c_void_p,c.c_uint16,c.c_uint];lib.libusb_control_transfer.restype=c.c_int
lib.libusb_error_name.argtypes=[c.c_int];lib.libusb_error_name.restype=c.c_char_p
lib.libusb_close.argtypes=[c.c_void_p];lib.libusb_free_device_list.argtypes=[c.POINTER(c.c_void_p),c.c_int];lib.libusb_exit.argtypes=[c.c_void_p]
ctx=c.c_void_p();rc=lib.libusb_init(c.byref(ctx));events=[]
if rc: raise RuntimeError(rc)
devices=c.POINTER(c.c_void_p)();n=lib.libusb_get_device_list(ctx,c.byref(devices))
try:
 for i in range(n):
  desc=(c.c_ubyte*18)();r=lib.libusb_get_device_descriptor(devices[i],desc)
  if r or int.from_bytes(bytes(desc)[8:10],'little')!=3010 or int.from_bytes(bytes(desc)[10:12],'little')!=43812:continue
  handle=c.c_void_p();r=lib.libusb_open(devices[i],c.byref(handle))
  events.append({'operation':'open','result':r,'error':lib.libusb_error_name(r).decode() if r else None})
  if r:break
  try:
   for j in range(15):
    buf=(c.c_ubyte*18)();t=time.monotonic()
    r=lib.libusb_control_transfer(handle,0x80,6,0x100,0,buf,18,1500)
    event={'at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'sample':j+1,'result':r,'seconds':time.monotonic()-t,'descriptor_hex':bytes(buf[:r]).hex() if r>=0 else None,'error':lib.libusb_error_name(r).decode() if r<0 else None}
    events.append(event);print(json.dumps(event),flush=True)
    if r<0:break
    time.sleep(2)
  finally:lib.libusb_close(handle)
  break
finally:
 lib.libusb_free_device_list(devices,1);lib.libusb_exit(ctx)
out={'at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'request':'USB standard GET_DESCRIPTOR DEVICE, 18 bytes; no interface claim, detach, reset or disk access','events':events}
p=pathlib.Path(__file__).parent/('usb_descriptor_'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'.json');p.write_text(json.dumps(out,indent=2));print(json.dumps({'artifact':str(p),'events':events}),flush=True)
