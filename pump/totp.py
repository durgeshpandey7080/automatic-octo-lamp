"""Pure-Python RFC 6238 TOTP (Time-Based One-Time Password) implementation.

Zero external dependencies: uses hashlib, hmac, struct, time, secrets, and base64.
Compatible with Google Authenticator, Microsoft Authenticator, Duo, and 1Password.
"""
import base64
import hashlib
import hmac
import secrets
import struct
import time
import urllib.parse


def generate_totp_secret(length=32):
    """Generate a high-entropy base32 secret key."""
    raw_bytes = secrets.token_bytes(20)
    return base64.b32encode(raw_bytes).decode('ascii')


def get_totp_code(secret, for_time=None, time_step=30, digits=6):
    """Calculate the 6-digit TOTP code for a given timestamp."""
    if for_time is None:
        for_time = time.time()
    counter = int(for_time // time_step)
    
    # Clean and pad secret if needed
    cleaned_secret = secret.replace(' ', '').upper()
    missing_padding = len(cleaned_secret) % 8
    if missing_padding:
        cleaned_secret += '=' * (8 - missing_padding)
    key = base64.b32decode(cleaned_secret, casefold=True)
    
    # Counter as 8-byte big-endian integer
    msg = struct.pack('>Q', counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    
    # Dynamic truncation
    offset = digest[-1] & 0x0F
    code_int = struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF
    code_val = code_int % (10 ** digits)
    return f'{code_val:0{digits}d}'


def verify_totp_code(secret, code, valid_window=1, for_time=None, time_step=30):
    """Verify a TOTP code within +- valid_window intervals (default +-30s drift tolerance)."""
    if not secret or not code:
        return False
    code = str(code).strip()
    if len(code) != 6 or not code.isdigit():
        return False
    
    now = time.time() if for_time is None else for_time
    for step in range(-valid_window, valid_window + 1):
        target_time = now + (step * time_step)
        expected = get_totp_code(secret, for_time=target_time, time_step=time_step)
        if hmac.compare_digest(expected, code):
            return True
    return False


def generate_backup_codes(count=8):
    """Generate human-readable one-time emergency backup recovery codes.
    
    Returns tuple of (plain_codes, hashed_codes_dict)
    """
    plain_codes = []
    hashed_dict = {}
    for _ in range(count):
        code = secrets.token_hex(4).upper()  # 8 characters, e.g. 'A1B2C3D4'
        plain_codes.append(code)
        code_hash = hashlib.sha256(code.encode('utf-8')).hexdigest()
        hashed_dict[code_hash] = False  # False means unconsumed
    return plain_codes, hashed_dict


def verify_and_consume_backup_code(hashed_dict, plain_code):
    """Verify and consume a backup code. Returns True if valid and unconsumed."""
    if not plain_code or not hashed_dict:
        return False
    plain_code = str(plain_code).strip().upper()
    code_hash = hashlib.sha256(plain_code.encode('utf-8')).hexdigest()
    if code_hash in hashed_dict and not hashed_dict[code_hash]:
        hashed_dict[code_hash] = True  # mark as consumed
        return True
    return False


def get_totp_uri(secret, username, issuer='HPCL Petrol Pump'):
    """Generate standard otpauth URI for QR codes and authenticator apps."""
    label = urllib.parse.quote(f'{issuer}:{username}')
    issuer_quoted = urllib.parse.quote(issuer)
    return f'otpauth://totp/{label}?secret={secret}&issuer={issuer_quoted}&algorithm=SHA1&digits=6&period=30'


def get_totp_qr_svg(secret, username, issuer='HPCL Petrol Pump', size=220):
    """Generate an SVG string representation of the TOTP QR code using ReportLab."""
    try:
        from reportlab.graphics.barcode import qr
        from reportlab.graphics.shapes import Drawing
        from reportlab.graphics import renderSVG

        uri = get_totp_uri(secret, username, issuer=issuer)
        widget = qr.QrCodeWidget(uri)
        bounds = widget.getBounds()
        w = bounds[2] - bounds[0]
        h = bounds[3] - bounds[1]
        d = Drawing(size, size, transform=[size / w, 0, 0, size / h, 0, 0])
        d.add(widget)
        raw_svg = renderSVG.drawToString(d)
        start = raw_svg.find('<svg')
        end = raw_svg.find('</svg>') + 6
        if start != -1 and end > start:
            return raw_svg[start:end]
    except Exception:
        pass
    return None

