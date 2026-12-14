"""Pinned #1513 style ownership: isRent decides, rentCount is a quantity."""

from gui.mods.offline_lan_0922.error_text import _error_text


def is_rental(style):
    return style is not None and bool(getattr(style, 'isRent', False))


def rental_battles(style):
    # Raw StyleItem defaults to isRent=False, rentCount=1. The GUI Style
    # wrapper masks that quantity for permanent styles; garage/cache owners
    # read the raw descriptor and must apply the same classification.
    if not is_rental(style):
        return 0
    return max(0, int(getattr(style, 'rentCount', 0) or 0))


def outfit_item_counts(outfit):
    """Count native independent units, expanding each applied-area bit."""
    result = {}
    if getattr(outfit, 'styleId', 0):
        return result
    for kind, name in ((1, 'paints'), (2, 'camouflages'), (3, 'decals')):
        for component in getattr(outfit, name, ()):
            # CustomizationOutfit.applyAreaBitmaskToDict expands these bits.
            key = (kind, int(component.id))
            result[key] = result.get(key, 0) + bin(int(component.appliedTo)).count('1')
    for component in getattr(outfit, 'modifications', ()):
        # Native modifications is an array of IDs, unlike the area components.
        key = (5, int(component))
        result[key] = result.get(key, 0) + 1
    return result


def report_outfit_transfer(updates):
    try:
        from gui.mods.offline_lan_0922.native_input_diagnostics import detailed_enabled, write_json_record
        if detailed_enabled() and updates:
            write_json_record('APPEARANCE TRANSFER', dict(stage='committed', items=[
                dict(type=kind, id=identifier, stock=bindings)
                for (kind, identifier), bindings in sorted(updates.items())]))
    except Exception as error:
        import sys
        sys.stdout.write('[Offline LAN 0.9.22] APPEARANCE DIAGNOSTIC transfer unavailable: %s\n' % _error_text(error))


def report_inventory(snapshot, cache):
    """Expose IGR ownership and remaining token restrictions in diagnostic runs."""
    try:
        _report_inventory(snapshot, cache)
    except Exception as error:
        # Observation must not prevent a valid garage from opening.
        import sys
        sys.stdout.write('[Offline LAN 0.9.22] APPEARANCE DIAGNOSTIC unavailable: %s\n' % _error_text(error))


def _report_inventory(snapshot, cache):
    from gui.mods.offline_lan_0922.native_input_diagnostics import detailed_enabled
    if not detailed_enabled():
        return
    from gui.mods.offline_lan_0922.native_input_diagnostics import write_json_record
    inventory = snapshot.get('customizationItems', {})
    rows = []
    for kind, items in ((1, cache.paints), (2, cache.camouflages),
                        (3, cache.decals), (5, cache.modifications)):
        for identifier, item in items.items():
            if 'premiumIGR' not in item.tags and 'IGR' not in item.tags:
                continue
            rows.append(dict(type=kind, id=int(identifier), tags=sorted(item.tags),
                bound=bool(item.isVehicleBound()), token=item.requiredToken,
                stock=inventory.get(kind, {}).get(int(identifier), {})))
    write_json_record('APPEARANCE INVENTORY', dict(
        seed=snapshot.get('appearanceStockSeed', 0),
        version=snapshot.get('appearanceStockVersion', 0),
        counts=dict((str(kind), len(items)) for kind, items in inventory.items()),
        igr=rows))


def report_style(stage, record, snapshot, styles, parser, identity, receipt=None):
    """Read-only evidence for one vehicle; logging must never affect a save."""
    try:
        import hashlib
        import json
        import sys
        from gui.mods.offline_lan_0922.account_rpc.garage import CUSTOMIZATION_ALL_SEASONS
        outfits = record.get('outfits', {})
        rows = []
        style_id = 0
        for season, raw in sorted(outfits.items()):
            descriptor = raw[0]
            encoded = descriptor.encode('utf-8') if isinstance(descriptor, type(u'')) else descriptor
            rows.append({'season': int(season), 'enabled': bool(raw[1]),
                         'bytes': len(encoded), 'sha1': hashlib.sha1(encoded).hexdigest()})
            if int(season) == CUSTOMIZATION_ALL_SEASONS and raw[1]:
                style_id = int(getattr(parser(descriptor), 'styleId', 0))
        style = styles.get(style_id)
        kind, item_id = identity(style.compactDescr) if style is not None else (0, 0)
        bindings = snapshot.get('customizationItems', {}).get(kind, {}).get(item_id, {})
        sys.stdout.write('[Offline LAN 0.9.22] STYLE STATE ' + json.dumps({
            'stage': stage, 'receipt': receipt, 'vehicle': record.get('id'),
            'vehicle_type': record.get('vehicleTypeCompactDescr'),
            'style': style_id, 'descriptor_known': style is not None,
            'is_rent': is_rental(style), 'raw_rent_count': getattr(style, 'rentCount', None),
            'stock': dict(bindings), 'outfits': rows}, separators=(',', ':')) + '\n')
    except Exception:
        # Unsupported/synthetic outfits must not change settlement admission.
        try:
            import sys
            sys.stdout.write('[Offline LAN 0.9.22] STYLE STATE unavailable stage=%s receipt=%s\n' % (stage, receipt))
        except Exception:
            pass
