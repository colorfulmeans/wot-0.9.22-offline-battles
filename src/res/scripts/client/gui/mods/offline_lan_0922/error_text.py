"""Error and value text as escaped ASCII, the same on Python 2 and 3.

Failure handling reads an error's text here, so a non-ASCII message cannot
raise while the failure is cleaned up and reported.
"""
from __future__ import print_function


def _ascii_text(value):
    """Return value as ASCII text, with every other character escaped.

    Python 2 cannot interpolate UTF-8 bytes into the JSON Unicode of a
    vehicle name, and str() of non-ASCII Unicode fails. Escaped ASCII is
    safe on both Pythons and keeps those characters readable in the log.
    Bytes that are not UTF-8 as a whole, such as a Python 2 Windows error
    in the GBK code page, keep each non-ASCII byte as a \\xNN escape, so
    the reader can still decode them in their own code page.
    """
    if isinstance(value, bytes):
        try:
            value = value.decode('utf-8')
        except UnicodeDecodeError:
            # Decoding only the parts that are valid UTF-8 would read some
            # GBK pairs as unrelated characters.
            return ''.join(
                chr(byte) if byte < 128 else '\\x%02x' % byte
                for byte in bytearray(value))
    else:
        value = u'%s' % (value,)
    return str(value.encode('ascii', 'backslashreplace').decode('ascii'))


def _error_text(error, with_type=False):
    """Return an error's text as escaped ASCII, safe on both Pythons.

    Python 2's str() fails on an error whose message is non-ASCII Unicode,
    so that text is read as Unicode instead; _ascii_text escapes either.
    ``with_type`` puts the error's type name first. An error whose text
    cannot be read is named by its type alone, so failure handling never
    raises while it reads an error.
    """
    name = type(error).__name__
    try:
        try:
            text = str(error)
        except UnicodeError:
            text = u'%s' % (error,)
        text = _ascii_text(text)
    except Exception:
        return name
    if with_type:
        return '%s: %s' % (name, text)
    return text
