"""Descriptor-based protected-file access shared by credential readers."""
import os
import stat
import struct


def private_descriptor(descriptor, *, directory=False):
    info = os.fstat(descriptor)
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if (not expected(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077 or (not directory and info.st_nlink != 1)):
        raise ValueError


def systemd_credential_acl_ok(descriptor, *, directory=False):
    """Accept root-owned read-only systemd LoadCredential ACLs limited strictly to current uid."""
    info = os.fstat(descriptor)
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    max_perm = 5 if directory else 4
    if (not expected(info.st_mode) or info.st_uid != 0
            or info.st_mode & 0o227 or (not directory and info.st_nlink != 1)):
        return False
    if info.st_mode & 0o070 == 0:
        return os.getuid() == 0
    try:
        raw = os.getxattr(descriptor, 'system.posix_acl_access')
    except (AttributeError, OSError):
        return False
    if len(raw) < 4 or (len(raw) - 4) % 8 != 0:
        return False
    version, = struct.unpack_from('<I', raw, 0)
    if version != 2:
        return False
    uid = os.getuid()
    granted_self = False
    for offset in range(4, len(raw), 8):
        tag, perm, qualifier = struct.unpack_from('<HHI', raw, offset)
        if tag == 0x01:  # ACL_USER_OBJ
            if perm > max_perm:
                return False
        elif tag == 0x02:  # ACL_USER
            if qualifier != uid or not (4 <= perm <= max_perm):
                return False
            granted_self = True
        elif tag == 0x04:  # ACL_GROUP_OBJ
            if perm != 0:
                return False
        elif tag == 0x08:  # ACL_GROUP
            return False
        elif tag == 0x10:  # ACL_MASK
            if perm > max_perm:
                return False
        elif tag == 0x20:  # ACL_OTHER
            if perm != 0:
                return False
        else:
            return False
    return granted_self


def open_directory(path):
    descriptor = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in path.parts[1:]:
            following = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = following
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise

