from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


VALID_DISPLAY_UNITS = ("ml", "L", "oz")


def validate_timezone(timezone_name: str) -> str:
    candidate = timezone_name.strip()
    try:
        ZoneInfo(candidate)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("Choose a valid IANA time zone.") from exc
    return candidate


def to_milliliters(value: float, display_unit: str) -> int:
    if display_unit not in VALID_DISPLAY_UNITS:
        raise ValueError("Unsupported display unit.")
    factor = {"ml": 1.0, "L": 1000.0, "oz": 29.5735295625}[display_unit]
    return round(float(value) * factor)


def from_milliliters(value_ml: float, display_unit: str) -> float:
    if display_unit not in VALID_DISPLAY_UNITS:
        raise ValueError("Unsupported display unit.")
    factor = {"ml": 1.0, "L": 1000.0, "oz": 29.5735295625}[display_unit]
    return float(value_ml) / factor


def format_volume(value_ml: float, display_unit: str) -> str:
    value = from_milliliters(value_ml, display_unit)
    if display_unit == "ml":
        return f"{round(value):,} ml"
    if display_unit == "L":
        return f"{value:,.2f}".rstrip("0").rstrip(".") + " L"
    return f"{value:,.1f} oz"
