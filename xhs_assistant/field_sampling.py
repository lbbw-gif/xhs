"""Per-note random eligibility, independent from immutable imported text."""
FIELDS = ('title', 'body')
LABELS = {'title': '标题', 'body': '正文'}


def state(c, note_id):
    result = {f: {'enabled': True, 'revision': 0} for f in FIELDS}
    for field, enabled, revision in c.execute(
            'SELECT field,enabled,revision FROM note_field_sampling WHERE note_id=?', (note_id,)):
        result[field] = {'enabled': bool(enabled), 'revision': revision}
    return result


def allowed(reference, field):
    return field not in FIELDS or (
        bool(reference[field].strip()) and reference.get('sampling', {}).get(field, {}).get('enabled', True))


def tokens(chosen):
    result = {}
    for field, reference in chosen.items():
        if field in FIELDS:
            result.setdefault(reference['note_id'], {})[field] = reference.get('sampling', {}).get(field, {}).get('revision', 0)
    return result


def validate_tokens(c, track, snapshot):
    for note_id, fields in snapshot.items():
        if not c.execute('SELECT 1 FROM notes WHERE id=? AND track_id=?', (note_id, track)).fetchone():
            raise ValueError('参考来源已变化，请重新取材。')
        current = state(c, note_id)
        for field, revision in fields.items():
            if field not in FIELDS or current[field]['revision'] != revision:
                raise ValueError('随机资格已变化，请重新取材。')


def validate_field(c, reference, field):
    if field in FIELDS and not state(c, reference['note_id'])[field]['enabled']:
        raise ValueError(LABELS[field]+'已移出随机池，请重新取材。')


def validate_blank(c, track, version, field, value):
    """A same-source blank requires a missing or disabled text field."""
    if field not in FIELDS or value != '' or version is None:
        raise ValueError('留空字段与参考来源不匹配。')
    found = c.execute(f'''SELECT n.id, v.{field} FROM notes n JOIN note_versions v ON v.note_id=n.id
        WHERE n.track_id=? AND v.id=? AND v.rowid=(SELECT max(rowid) FROM note_versions WHERE note_id=n.id)''',
                      (track, version)).fetchone()
    if not found or (found[1].strip() and state(c, found[0])[field]['enabled']):
        raise ValueError('随机资格或参考来源已变化，请重新取材。')
