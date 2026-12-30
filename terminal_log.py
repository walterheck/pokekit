"""Readable terminal events; the runner retains full JSON in its audit log."""
import os
import sys


FALLBACK_REASONS = {
    'incomplete_dimensions': 'Missing weight or height',
    'missing_card_action': 'No clear detail page action',
    'low_name_confidence': 'Low nickname confidence',
    'name_mismatch': 'Displayed name differs from proposal',
    'glyph_unconfirmed': 'No unique inline gender symbol',
    'glyph_disagrees': 'Full name and gender symbol disagree',
    'name_crop_unconfirmed': 'No independent whole-name reading',
    'name_crop_unreadable': 'Whole-name crop unreadable',
    'name_crop_disagrees': 'Whole-name crop and full screen disagree',
    'prefix_unreadable': 'Name prefix crop unreadable',
    'prefix_disagrees': 'Name prefix crop and full screen disagree',
    'percentage_unreadable': 'Percentage crop unreadable',
    'percentage_invalid': 'Invalid percentage in crop',
    'percentage_disagrees': 'Percentage crop and full screen disagree',
}


def fallback_label(reason):
    # Never echo arbitrary OCR or unknown log fields in diagnostics.
    if isinstance(reason, str) and reason in FALLBACK_REASONS:
        return FALLBACK_REASONS[reason]
    return 'Visual check inconclusive'


def color_enabled(mode='auto'):
    return mode == 'always' or (mode == 'auto' and sys.stdout.isatty() and 'NO_COLOR' not in os.environ)


def format_event(record, color=False):
    status = record['status']
    labels = {'started': ('START', 36), 'proposed': ('READ', 36),
              'restoring_app': ('OPEN', 33), 'app_restored': ('OPEN', 32),
              'waiting_detail': ('WAIT', 33), 'detail_ready': ('READY', 32),
              'paused': ('PAUSE', 33), 'skipped_recovery': ('SKIP', 33),
              'save_pending': ('SAVE', 33), 'renamed': ('SAVED', 32),
              'verification_fallback': ('CHECK', 33),
              'skipped': ('SKIP', 90), 'skipped_unreadable': ('SKIP', 33),
              'skipped_appraisal': ('SKIP', 33),
              'skipped_gender': ('SKIP', 33),
              'retry_appraisal': ('RETRY', 33), 'retry_read': ('RETRY', 33),
              'batch_complete': ('DONE', 32), 'stopped': ('STOP', 31)}
    label, shade = labels.get(status, (status.upper(), 37))
    if status == 'restoring_app':
        message = 'Switching to or starting Pokémon GO'
    elif status == 'app_restored':
        message = 'Pokémon GO is foreground'
    elif status == 'started':
        limit = record.get('limit')
        duration = str(limit) + ' Pokémon maximum' if limit is not None else 'until the end'
        if record.get('continuous'):
            duration = f'continuous · {limit} Pokémon maximum across batches' if limit is not None else 'continuous until stopped'
        message = f"{'Renaming' if record['apply'] else 'Previewing'} · {duration} · device {record.get('serial', '')}"
        message += f"\n           Log: {record['run_dir']}/events.jsonl"
    elif status == 'waiting_detail':
        message = record.get('reason', 'Waiting for a Pokémon detail page')
    elif status == 'detail_ready':
        message = f"{record['name']} · stable detail page ready"
    elif status == 'paused':
        message = f"{record['reason']} · control released · open a different Pokémon detail page"
    elif status == 'skipped_recovery':
        message = f"{record['name']} · {record['reason']} · no edit attempted"
    elif status == 'verification_fallback':
        message = fallback_label(record.get('reason')) + ' · checking editor'
    elif status in ('proposed', 'save_pending', 'renamed'):
        message = f"{record['old_name']} → {record['new_name']}"
        if 'ivs' in record:
            message += ' · IV ' + '/'.join(map(str, record['ivs']))
        if status == 'renamed':
            check = {'visual': 'confirmed on detail page',
                     'editor': 'verified in editor',
                     'editor_fallback': 'verified in editor (fallback)'}
            message += ' · ' + check.get(record.get('verification'), 'verified')
    elif status == 'skipped':
        message = f"{record['name']} · keeping existing nickname"
    elif status == 'skipped_unreadable':
        message = f"{record.get('name', 'Pokémon')} · unreadable after 3 detail reads · skipped"
    elif status == 'skipped_appraisal':
        message = f"{record['name']} · appraisal unreadable · skipped"
    elif status == 'skipped_gender':
        message = f"{record['name']} · gender unreadable after 3 reads · skipped"
    elif status == 'retry_appraisal':
        message = f"{record['name']} · appraisal attempt {record['attempt']}"
    elif status == 'retry_read':
        message = f"{record['context']} · read attempt {record['attempt']} · {record['reason']}"
    else:
        message = record.get('reason', 'Batch complete')
        message += f" · {record.get('visited', 0)} visited · {record.get('renamed', 0)} renamed · {record.get('skipped', 0)} skipped"
        if record.get('previewed'):
            message += f" · {record['previewed']} previewed"
    stamp = record.get('clock', '')
    badge = f'{label:5}'
    if color:
        badge = f'\033[{shade}m{badge}\033[0m'
        stamp = f'\033[90m{stamp}\033[0m'
    return f'{stamp}  {badge}  {message}'
