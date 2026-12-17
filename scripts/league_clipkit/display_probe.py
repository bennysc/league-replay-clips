import ctypes as C,struct,json,pathlib,time,sys
u=C.WinDLL('user32',use_last_error=True)
def call(name,*args):
 rc=getattr(u,name)(*args)
 if rc:raise OSError(rc,name)
u.QueryDisplayConfig.argtypes=[C.c_uint32,C.c_void_p,C.c_void_p,C.c_void_p,C.c_void_p,C.c_void_p]
u.DisplayConfigGetDeviceInfo.argtypes=[C.c_void_p];u.DisplayConfigSetDeviceInfo.argtypes=[C.c_void_p]
def packet(t,sz,luid,ident):return C.create_string_buffer(struct.pack('<II',t,sz)+luid+struct.pack('<I',ident)+bytes(sz-20),sz)
def paths():
 n=C.c_uint32();m=C.c_uint32();call('GetDisplayConfigBufferSizes',2,C.byref(n),C.byref(m))
 p=C.create_string_buffer(n.value*72);modes=C.create_string_buffer(m.value*64);call('QueryDisplayConfig',2,C.byref(n),p,C.byref(m),modes,None)
 out=[]
 for i in range(n.value):
  raw=p.raw[i*72:(i+1)*72];src=raw[:8];sid=struct.unpack_from('<I',raw,8)[0];luid=raw[20:28];tid=struct.unpack_from('<I',raw,28)[0]
  name=packet(1,84,src,sid);call('DisplayConfigGetDeviceInfo',name);gdi=name.raw[20:].decode('utf-16-le').split('\0')[0]
  target=packet(2,420,luid,tid);call('DisplayConfigGetDeviceInfo',target);friendly=target.raw[36:164].decode('utf-16-le').split('\0')[0]
  color=packet(15,36,luid,tid);rc=u.DisplayConfigGetDeviceInfo(color)
  if rc:
   color=packet(9,32,luid,tid);call('DisplayConfigGetDeviceInfo',color);flags=struct.unpack_from('<I',color.raw,20)[0];hdr=bool(flags&2);mode=None
  else:flags=struct.unpack_from('<I',color.raw,20)[0];hdr=bool(flags&32);mode=struct.unpack_from('<I',color.raw,32)[0]
  out.append({'gdi':gdi,'name':friendly,'target_id':tid,'adapter':luid.hex(),'hdr_enabled':hdr,'active_color_mode':mode,'modern':not bool(rc)})
 return out
u.GetClientRect.argtypes=[C.c_void_p,C.c_void_p];u.IsIconic.argtypes=[C.c_void_p]
u.FindWindowW.argtypes=[C.c_wchar_p,C.c_wchar_p];u.FindWindowW.restype=C.c_void_p
u.MonitorFromWindow.argtypes=[C.c_void_p,C.c_uint];u.MonitorFromWindow.restype=C.c_void_p
u.GetMonitorInfoW.argtypes=[C.c_void_p,C.c_void_p]
class MI(C.Structure):_fields_=[('sz',C.c_uint32),('rect',C.c_long*4),('work',C.c_long*4),('flags',C.c_uint32),('device',C.c_wchar*32)]
def refresh_window():
 global hwnd,mi
 hwnd=u.FindWindowW(None,'League of Legends (TM) Client');mi=MI();mi.sz=C.sizeof(mi)
 if not hwnd:raise RuntimeError('Replay window not found')
 if not u.GetMonitorInfoW(u.MonitorFromWindow(hwnd,2),C.byref(mi)):raise C.WinError()
 return hwnd

refresh_window()
