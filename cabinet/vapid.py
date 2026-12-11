"""RFC 8292 VAPID/ES256 with the OpenSSL library shipped with CPython TLS."""
import base64
import ctypes as ct
from ctypes.util import find_library
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import sys
import time


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


@lru_cache(maxsize=1)
def crypto():
    if sys.platform == "win32":
        library = str(Path(sys.executable).resolve().with_name("libcrypto-3.dll"))
        if not Path(library).is_file():
            library = str(Path(sys.base_prefix) / "DLLs" / "libcrypto-3.dll")
    else:
        library = find_library("crypto")
    if not library:
        raise RuntimeError("OpenSSL libcrypto is unavailable")
    lib = ct.CDLL(library)
    ptr, integer, bufs = ct.c_void_p, ct.c_int, ct.POINTER(ct.c_void_p)
    signatures = {
        "EC_KEY_new_by_curve_name": (ptr,[integer]), "EC_KEY_generate_key": (integer,[ptr]),
        "EC_KEY_free": (None,[ptr]), "i2d_ECPrivateKey": (integer,[ptr,bufs]),
        "i2o_ECPublicKey": (integer,[ptr,bufs]), "d2i_ECPrivateKey": (ptr,[bufs,bufs,ct.c_long]),
        "ECDSA_do_sign": (ptr,[ptr,integer,ptr]), "ECDSA_SIG_free": (None,[ptr]),
        "ECDSA_SIG_get0": (None,[ptr,bufs,bufs]), "BN_bn2binpad": (integer,[ptr,ptr,integer]),
    }
    for name,(result,arguments) in signatures.items():
        fun=getattr(lib,name)
        fun.restype, fun.argtypes = result, arguments
    return lib


def encoded_key(function, key):
    size = function(key,None)
    if not 0 < size < 1024:
        raise RuntimeError("OpenSSL key size error")
    buf = ct.create_string_buffer(size)
    pos = ct.c_void_p(ct.addressof(buf))
    if function(key,ct.byref(pos)) != size:
        raise RuntimeError("OpenSSL key encoding failed")
    return buf.raw


def generate():
    lib = crypto()
    key = lib.EC_KEY_new_by_curve_name(415)  # NID_X9_62_prime256v1
    if not key:
        raise RuntimeError("OpenSSL P-256 is unavailable")
    try:
        if lib.EC_KEY_generate_key(key)!=1:
            raise RuntimeError("OpenSSL key generation failed")
        return encoded_key(lib.i2d_ECPrivateKey,key), b64(encoded_key(lib.i2o_ECPublicKey,key))
    finally:
        lib.EC_KEY_free(key)


def signature(der, message):
    lib = crypto()
    buf = ct.create_string_buffer(der)
    pos = ct.c_void_p(ct.addressof(buf))
    key = lib.d2i_ECPrivateKey(None,ct.byref(pos),len(der))
    if not key:
        raise RuntimeError("Stored push signing key is invalid")
    try:
        digest = hashlib.sha256(message).digest()
        sig = lib.ECDSA_do_sign(digest,len(digest),key)
        if not sig:
            raise RuntimeError("Push signature failed")
        try:
            r,s=ct.c_void_p(),ct.c_void_p()
            lib.ECDSA_SIG_get0(sig,ct.byref(r),ct.byref(s))
            parts=[]
            for num in (r,s):
                out=ct.create_string_buffer(32)
                if lib.BN_bn2binpad(num,out,32)!=32:
                    raise RuntimeError("Invalid ES256 signature size")
                parts.append(out.raw)
            return b"".join(parts)
        finally:
            lib.ECDSA_SIG_free(sig)
    finally:
        lib.EC_KEY_free(key)


def authorization(der, public, audience, contact):
    def part(data):
        return b64(json.dumps(data,separators=(",",":")).encode())
    token=part({"typ":"JWT","alg":"ES256"})+"."+part({
        "aud":audience,"exp":int(time.time())+3600,"sub":contact})
    return "vapid t="+token+"."+b64(signature(der,token.encode("ascii")))+", k="+public
