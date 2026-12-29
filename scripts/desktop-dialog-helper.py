import sys, ctypes, ctypes.wintypes as wt, time
mode, pid = sys.argv[1], int(sys.argv[2])
user32 = ctypes.windll.user32
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
found = []
def cb(hwnd, lparam):
    p = wt.DWORD(); user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
    if p.value == pid and user32.IsWindowVisible(hwnd):
        cls = ctypes.create_unicode_buffer(128); user32.GetClassNameW(hwnd, cls, 128)
        title = ctypes.create_unicode_buffer(256); user32.GetWindowTextW(hwnd, title, 256)
        if mode == 'close_dialog' and cls.value == '#32770':
            user32.PostMessageW(hwnd, 0x0010, 0, 0)
            found.append((hex(hwnd), cls.value, title.value))
        elif mode == 'list':
            found.append((hex(hwnd), cls.value, title.value))
    return True
user32.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_ssize_t)(cb), 0)
print('FOUND', found)
