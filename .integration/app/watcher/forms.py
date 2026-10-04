"""Forms for the in-app control panel."""
from django import forms

from .models import Currency, Operation


def _plain(value):
    """Decimal("45000.00") -> 45000 so the form shows what the user typed."""
    if value is not None and value == value.to_integral_value():
        return int(value)
    return value


def _join(values):
    return ", ".join(values or [])


def _split(text):
    return [p.strip() for p in (text or "").split(",") if p.strip()]


class SearchCriteriaForm(forms.Form):
    """Plain-language editor for a SearchCriteria row (lists as comma text)."""

    name = forms.CharField(required=False, max_length=120, label="Name",
                           help_text="How this search is labeled on the Matches page.")
    enabled = forms.BooleanField(required=False, label="Enabled")
    neighborhoods = forms.CharField(
        required=False, label="Neighborhoods",
        help_text="Comma-separated canonical names, e.g. Villa Urquiza, Belgrano.",
    )
    operation_type = forms.ChoiceField(choices=Operation.choices, label="Operation")
    price_currency = forms.ChoiceField(choices=Currency.choices, label="Price currency")
    price_min = forms.DecimalField(required=False, min_value=0, label="Price min")
    price_max = forms.DecimalField(required=False, min_value=0, label="Price max")
    m2_min = forms.DecimalField(required=False, min_value=0, label="m² min")
    m2_max = forms.DecimalField(required=False, min_value=0, label="m² max")
    property_types = forms.CharField(
        required=False, label="Property types",
        help_text=("Comma-separated; leave blank for any (e.g. Departamento, PH). "
                   "Put a minus in front to exclude a word (e.g. -Local, -Fondo de comercio)."),
    )
    rooms_min = forms.IntegerField(required=False, min_value=0, label="Rooms min")
    rooms_max = forms.IntegerField(required=False, min_value=0, label="Rooms max")

    # Cross-field (min <= max) errors land on these three; wire aria-describedby
    # to the error container the template always renders next to each field
    # (Section 6.1). Django 5+ sets aria-invalid on bound fields automatically.
    _ERROR_LINKED_FIELDS = ("price_max", "m2_max", "rooms_max")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in self._ERROR_LINKED_FIELDS:
            self.fields[name].widget.attrs["aria-describedby"] = f"id_{name}_error"

    # fields displayed/handled as comma-separated lists
    LIST_FIELDS = ("neighborhoods", "property_types")
    # (label, attr) pairs in display order, for the change summary
    TRACKED = [
        ("Name", "name"), ("Enabled", "enabled"), ("Neighborhoods", "neighborhoods"),
        ("Operation", "operation_type"), ("Currency", "price_currency"),
        ("Price min", "price_min"), ("Price max", "price_max"),
        ("m² min", "m2_min"), ("m² max", "m2_max"),
        ("Property types", "property_types"), ("Rooms min", "rooms_min"),
        ("Rooms max", "rooms_max"),
    ]

    @classmethod
    def initial_from(cls, c):
        return {
            "name": c.name,
            "enabled": c.enabled,
            "neighborhoods": _join(c.neighborhoods),
            "operation_type": c.operation_type,
            "price_currency": c.price_currency,
            "price_min": _plain(c.price_min), "price_max": _plain(c.price_max),
            "m2_min": _plain(c.m2_min), "m2_max": _plain(c.m2_max),
            "property_types": _join(c.property_types),
            "rooms_min": c.rooms_min, "rooms_max": c.rooms_max,
        }

    def _pairs(self):
        yield from (
            ("price_min", "price_max", "Price"),
            ("m2_min", "m2_max", "m²"),
            ("rooms_min", "rooms_max", "Rooms"),
        )

    def clean(self):
        cleaned = super().clean()
        for lo, hi, label in self._pairs():
            a, b = cleaned.get(lo), cleaned.get(hi)
            if a is not None and b is not None and a > b:
                self.add_error(hi, f"{label} max must be ≥ {label} min.")
        return cleaned

    def apply(self, c):
        """Write cleaned values onto the instance; return human-readable changes."""
        d = self.cleaned_data
        new = {
            "name": d["name"].strip() or c.name,  # blank keeps the current name
            "enabled": d["enabled"],
            "neighborhoods": _split(d["neighborhoods"]),
            "operation_type": d["operation_type"],
            "price_currency": d["price_currency"],
            "price_min": d["price_min"], "price_max": d["price_max"],
            "m2_min": d["m2_min"], "m2_max": d["m2_max"],
            "property_types": _split(d["property_types"]),
            "rooms_min": d["rooms_min"], "rooms_max": d["rooms_max"],
        }
        changes = []
        for label, attr in self.TRACKED:
            old = getattr(c, attr)
            if old != new[attr]:
                changes.append(f"{label}: {old or '—'} → {new[attr] or '—'}")
                setattr(c, attr, new[attr])
        if changes:
            c.save()
        return changes
