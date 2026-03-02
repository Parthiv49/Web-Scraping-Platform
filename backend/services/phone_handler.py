"""
Phone Handler - Redirects to unified phone_extractor module.
Kept for backward compatibility with imports across the codebase.
"""

from services.phone_extractor import (
    get_phone,
    extract_phone_from_container,
    reveal_phone_on_page,
    is_valid_phone,
    extract_phones_from_text,
    dismiss_popups,
)

__all__ = [
    'get_phone',
    'extract_phone_from_container',
    'reveal_phone_on_page',
    'is_valid_phone',
    'extract_phones_from_text',
    'dismiss_popups',
]
