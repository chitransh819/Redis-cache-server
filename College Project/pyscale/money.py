"""Exact conversion helpers for Indian rupees and paise."""

from decimal import Decimal, InvalidOperation


class InvalidMoneyError(ValueError):
    """Raised when a money amount is imprecise, negative, or malformed."""


def rupees_to_paise(amount: str | Decimal | int) -> int:
    """Convert an exact rupee amount to integer paise; floats are deliberately rejected."""
    if isinstance(amount, bool) or isinstance(amount, float):
        raise InvalidMoneyError("provide rupees as a decimal string, Decimal, or integer")
    try:
        rupees = Decimal(amount)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise InvalidMoneyError("invalid rupee amount") from exc
    if not rupees.is_finite() or rupees < 0:
        raise InvalidMoneyError("rupee amount must be finite and non-negative")
    paise = rupees * 100
    if paise != paise.to_integral_value():
        raise InvalidMoneyError("rupee amount cannot have fractions of a paisa")
    return int(paise)


def paise_to_rupees(amount_paise: int) -> str:
    """Format integer paise as a fixed two-decimal rupee string."""
    if type(amount_paise) is not int or amount_paise < 0:
        raise InvalidMoneyError("paise amount must be a non-negative integer")
    rupees, paise = divmod(amount_paise, 100)
    return f"{rupees}.{paise:02d}"
