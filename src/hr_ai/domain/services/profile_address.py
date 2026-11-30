ADDRESS_FIELDS = {"address", "present_address"}
ADDRESS_COMPONENTS = {
    "Address line 1": "ADDRESS1",
    "Address line 2": "ADDRESS2",
    "City": "CITY",
    "Country": "COUNTRY",
    "State or province": "STATE",
    "Postal code": "PINCODE",
}


def parse_profile_address(value: str) -> dict[str, str]:
    """Parse labeled address lines without guessing components or location codes."""
    labels = {label.casefold(): key for label, key in ADDRESS_COMPONENTS.items()}
    components: dict[str, str] = {}
    for line in value.replace(";", "\n").splitlines():
        if not line.strip():
            continue
        label, separator, text = line.partition(":")
        key = labels.get(label.strip().casefold())
        if not separator or key is None or key in components:
            raise ValueError("Use each address label once.")
        if not text.strip() and key != "ADDRESS2":
            raise ValueError("Enter a value for each address component.")
        components[key] = text.strip()
    required = set(ADDRESS_COMPONENTS.values()) - {"ADDRESS2"}
    if not required <= components.keys():
        raise ValueError("Enter each address component except optional address line 2.")
    return components
