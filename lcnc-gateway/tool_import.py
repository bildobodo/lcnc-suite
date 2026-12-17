"""Tool source dispatch and isolated import worker; legacy Fusion parser is unchanged."""
import sys
import json
import math
from freecad_import import _json, decode_freecad_blob, parse_freecad_data, parse_bit, _deduplicate, MAX_TOOLS
from fusion_import import parse_fusion_library


def parse_mixed_library(data, unit):
    """A portable collection of source definitions, never executable CAD files.

    Each entry goes through its source adapter. Global deduplication also catches
    number collisions between CAD systems, so metadata refresh can refuse them.
    """
    if type(data.get('version')) is not int or data['version'] not in (1, 2) or unit not in ('mm', 'in'):
        raise ValueError('Unsupported LCNC tool library version or machine units')
    entries = data.get('tools')
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_TOOLS:
        raise ValueError('LCNC tool library must contain 1 to 2000 tools')
    example = data.get('is_example', False)
    if type(example) is not bool:
        raise ValueError('LCNC is_example must be a boolean')
    result = []
    for index, entry in enumerate(entries, 1):
        if not isinstance(entry, dict) or not isinstance(entry.get('data'), dict):
            raise ValueError(f'LCNC tool {index}: source and data object required')
        raw = entry['data']
        try:
            if entry.get('source') == 'fusion360':
                number = raw.get('post-process', {}).get('number')
                if type(number) is not int or not 1 <= number <= 99999:
                    raise ValueError('Fusion tool number must be an integer from 1 to 99999')
                parsed, _ = parse_fusion_library({'data': [raw]}, unit)
                tool = parsed[0]
            elif entry.get('source') == 'freecad':
                tool = parse_bit(raw.get('bit'), raw.get('nr'), raw.get('id', ''), unit, raw.get('geometry'))
            else:
                raise ValueError('Unknown source (expected fusion360 or freecad)')
            if not math.isfinite(tool['D']) or tool['D'] <= 0:
                raise ValueError('Tool diameter must be finite and positive')
            if 'example_z_mm' in entry:
                nominal = entry['example_z_mm']
                if not example or type(nominal) not in (int, float) or not math.isfinite(nominal) or nominal <= 0:
                    raise ValueError('example_z_mm requires an example library and a finite positive number')
                tool['example_z_offset'] = float(nominal) / (25.4 if unit == 'in' else 1.0)
            elif example:
                # Compatibility with earlier example files without setup values.
                tool['example_z_offset'] = max(tool.get('body_length') or 0, tool['oal'])
            # Reject overflow from unit conversions before it reaches the UI.
            json.dumps(tool, allow_nan=False)
        except (ValueError, TypeError, AttributeError, IndexError, KeyError, OverflowError) as e:
            raise ValueError(f'LCNC tool {index}: {e}') from e
        if example:
            tool['is_example'] = True
        result.append(tool)
    return _deduplicate(result)


def initial_z_offset(tool):
    """Replacement-table policy; metadata refresh never calls this helper."""
    if tool.get('is_example'):
        return tool['example_z_offset']
    if tool.get('source_format') == 'freecad':
        return 0.0
    return tool.get('body_length') or tool.get('oal') or 0.0


def _as_read_wrong(ch):
    """The byte a wrong reader made `ch` of: Latin-1 and Windows-1252 in one,
    as the programs that do it (a byte cp1252 leaves open stays itself)."""
    n = ord(ch)
    return n.to_bytes(1, 'big') if n < 256 else ch.encode('cp1252')


def _readable(text):
    """Letters and signs a tool is described with: Latin with its accents, Greek,
    punctuation and technical signs (and cp1252's own: a text still damaged once
    more). Two real signs side by side that happen to make ONE of another script
    ("ß°") are no damage."""
    return all(ord(c) <= 0x17F or c in 'ƒȘșȚțˆ˜' or 0x370 <= ord(c) <= 0x3FF or 0x2000 <= ord(c) <= 0x2BFF
               for c in text)


def undo_misread(text):
    """A text whose UTF-8 was read as Latin-1 / Windows-1252 and stored that
    way, once or several times ("FrÃ¤ser"), as it was — or the text as it is.
    Undone is only what is damaged WHOLE (every non-ASCII sign part of a valid
    UTF-8 sequence) AND has the mark of it, a Â, Ã or â before a sign: every
    umlaut, ° and dash makes one, right words do not. "Å³", "Î©" or "Ä°C"
    alone could be either, and stay."""
    if not any(c in text for c in 'ÂÃâ'):
        return text
    while not text.isascii():
        try:
            before = b''.join(map(_as_read_wrong, text)).decode('utf-8')
        except UnicodeError:
            return text
        if not _readable(before):
            return text
        text = before
    return text


#: What a person reads of a tool. Not its identity (source_id, fusion_guid) nor
#: the source's own record (source_metadata): those stay as the file has them,
#: and a refresh compares the identity whichever of the two is damaged
#: (tool_refresh; Fable, 2026-12-17).
_TEXTS = ('description', 'material', 'holder', 'presets')


def repaired(value):
    """`value` with every text in it undone (undo_misread), keys and a preset's
    guid untouched."""
    if isinstance(value, str):
        return undo_misread(value)
    if isinstance(value, dict):
        return {k: v if k == 'guid' else repaired(v) for k, v in value.items()}
    if isinstance(value, list):
        return [repaired(v) for v in value]
    return value


def decode_tool_blob(raw, unit):
    """The file's tools → (parsed, skipped). A tool whose texts were damaged on
    their way into the file carries them repaired and says so (`text_repaired`:
    the preview names it; no field of the library). Seen 2026-12-15: every
    umlaut and degree sign of a Fusion export read wrong three times over."""
    both = _decode_tool_blob(raw, unit)
    for tools in both:
        for tool in tools:
            fixed = {k: repaired(tool[k]) for k in _TEXTS if k in tool}
            if any(tool[k] != v for k, v in fixed.items()):
                tool.update(fixed, text_repaired=True)
    return both


def _decode_tool_blob(raw, unit):
    if raw.startswith(b'PK'):
        return decode_freecad_blob(raw, unit)
    data = _json(raw)
    if isinstance(data, dict) and data.get('format') == 'lcnc-tool-library':
        return parse_mixed_library(data, unit)
    if isinstance(data, dict) and isinstance(data.get('data'), list):
        return parse_fusion_library(data, unit)
    return parse_freecad_data(data, unit)


def main():
    import msgspec
    try:
        ctx = msgspec.msgpack.decode(sys.stdin.buffer.read())
        parsed, skipped = decode_tool_blob(ctx['raw'], ctx['unit'])
    except ValueError as e:
        print(str(e), file=sys.stderr)
        sys.exit(4)
    except Exception as e:
        print(f'{type(e).__name__}: {e}', file=sys.stderr)
        sys.exit(3)
    sys.stdout.buffer.write(msgspec.msgpack.encode({'parsed': parsed, 'skipped': skipped}))


if __name__ == '__main__':
    main()
