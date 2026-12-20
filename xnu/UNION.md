# PLQ110 SMP / XNU 11417 union directory enumeration

Build with `python3 xnu/build.py union` under the workflow's fixed Xcode 16.4.
This entry builds BSD objects only. It does not link a kernel or package a boot image.

Public inputs:

- Apple XNU `43a90889846e00bfb5cf1d255cdc0a701a1e05a4`, `bsd/vfs/vfs_attrlist.c`,
  `bsd/vfs/vfs_lookup.c`, and `bsd/vfs/vfs_syscalls.c`.
- UniXNU `137740473de6ce9026484f69eb3c5d1703cf77ee`,
  `patches/xnu/native-union-getattrlistbulk.patch` and
  `patches/xnu/native-union-lower-directory.patch`.
- The same UniXNU revision's `patches/xnu-12377/native-union-readdir-eof.patch`
  documents why an upper-directory batch must not report final EOF.

`union-enumeration.patch` adapts those public changes to 11417 and pairs lower
directory replacement with the original MAC/open/close/reference lifecycle.
Bulk descriptor replacement shares the offset lock used by directory reads and
seek. Snapshot enumeration remains on its requested snapshot. Lower lookup/open
errors retain their original values; no corresponding lower directory remains EOF.

Outputs:

- `vfs_attrlist.plq110.union.o`
- `vfs_lookup.plq110.union.o`
- `vfs_syscalls.plq110.pid1.o`, retaining the existing public PID 1 fsgetpath probes

The report records object and patched-source SHA-256 values. A successful build
is compilation evidence only. Runtime acceptance requires enumeration of the
actual mounted union directories, application registration, and the same boot's
service and display evidence. No fixed entry count is assumed.
