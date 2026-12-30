"""Read small, privacy-filtered summaries of local automation logs."""

from collections import deque
from datetime import datetime, timezone
from pathlib import Path
import re

from gift_log import BATCH_TOOLS, PREPARATION, SKIP_LABELS, STOP_MESSAGES, gift_progress
from run_metrics import records
from species import known_species


def _time(value):
    if isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if stamp.tzinfo is not None:
                return stamp
        except ValueError:
            pass
    return None


def _rename_item(event, status):
    # A custom name or arbitrary OCR text should not appear in the web UI.
    name = event.get('name' if status == 'skipped' else 'old_name')
    species = known_species(name) if isinstance(name, str) else None
    before = species['name'] if species else 'Pokémon'
    after = ''
    candidate = event.get('new_name')
    if species and isinstance(candidate, str) and status != 'skipped':
        base = before.rstrip('♂♀')
        # A species itself can end in a digit, e.g. Porygon2.
        for suffix in re.finditer(r'(?=([♂♀]?(?:100|[1-9]?[0-9])$))', candidate):
            stem = candidate[:suffix.start()]
            if stem and stem == base[:12 - len(suffix[1])].rstrip():
                after = candidate
                break
    ivs = event.get('ivs')
    if not (isinstance(ivs, list) and len(ivs) == 3 and
            all(type(v) is int and 0 <= v <= 15 for v in ivs)):
        ivs = None
    return dict(before=before, after=after, status=status, ivs=ivs)


class CombinedVisits:
    """Reduce sanitized live events or log records into one row per friend."""

    def __init__(self, limit=100):
        self.items = deque(maxlen=limit)
        self.visited = self.opened = self.sent = self.skipped = 0
        self.pending = self.unverified = 0
        self.limit_reasons = {}
        self._action = None

    def observe(self, event):
        status = event['status']
        friend = event.get('friend')
        if status == 'gift_friend' and friend:
            self.visited += 1
            self.items.appendleft(dict(before=friend))
            self._action = 'open'
            return

        # A receipt can only resolve a tap in the same visit and action.
        # A swipe, interruption or conflicting event leaves that tap pending.
        action, self._action = self._action, None
        if not action or not self.items or action != event.get('action') or friend != self.items[0]['before']:
            return
        row = self.items[0]
        result = row.get(action, {})
        if status == 'gift_limited' and 'reason' in event:
            # A limit can appear either while choosing a gift or after a tap.
            if result.get('status') == 'pending':
                self.pending -= 1
            self.limit_reasons[action] = event['reason']
            state = 'skipped'
        elif result.get('status') == 'pending':
            if status == 'gift_verified':
                state = 'verified'
                if action == 'open':
                    self.opened += 1
                else:
                    self.sent += 1
            elif status == 'gift_unverified' and event.get('attempted') is True:
                state = 'unverified'
                self.unverified += 1
            else:
                return
            self.pending -= 1
        elif status == 'gift_skipped':
            state = 'skipped'
        elif action == 'send' and row['open']['status'] == 'unverified':
            # An uncertain opening may only be followed by a skipped send.
            return
        elif (action == 'send' and row['open']['status'] == 'skipped' and
              status == 'gift_unverified' and event.get('attempted') is False):
            # Closing a capped incoming card can reveal a different trainer.
            state = 'unverified'
            self.unverified += 1
        elif status == 'gift_pending':
            state = 'pending'
            self.pending += 1
        elif action == 'send' and status in PREPARATION:
            state = 'checked'
        else:
            return

        if state == 'skipped' and action == 'send' and row['open']['status'] == 'skipped':
            self.skipped += 1
        if state in ('pending', 'checked'):
            self._action = action
        elif action == 'open':
            self._action = 'send'
        # Replace rows so shallow live snapshots stay stable across events.
        fields = {k: event[k] for k in ('reason', 'observed_name', 'attempted', 'sticker_attached') if k in event}
        updated = {**row, action: dict(result, status=state, **fields)}
        if 'alternate_name' in event:
            updated['alternate_name'] = event['alternate_name']
        self.items[0] = updated


def _summary(path, *, all_friends=False):
    items = deque(maxlen=100)
    combined = None
    limit_reasons = {}
    first = terminal = previous = None
    tool, preview, sticker, batch = 'rename', False, False, False
    visited = skipped = changed = pending = unverified = 0

    for event in records(path):
        status = event.get('status')
        if not isinstance(status, str):
            previous = None
            if tool == 'combined':
                combined.observe(dict(status='gap'))
            continue
        if first is None:
            first = _time(event.get('time')) or datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        if status == 'started':
            batch = event.get('batch') is True
            if event.get('tool') in BATCH_TOOLS:
                tool = event['tool']
                sticker = tool != 'open' and event.get('sticker') is True
                if tool == 'combined':
                    combined = CombinedVisits(limit=None if all_friends else 100)
                elif all_friends:
                    items = deque(items)
            else:
                preview = event.get('apply') is False
        if status in ('retry_read', 'retry_appraisal', 'verification_fallback'):
            continue
        if status in ('batch_complete', 'stopped'):
            terminal = event
            if tool == 'rename' and event.get('apply') is False:
                preview = True
        if tool != 'rename':
            progress = gift_progress(tool, event)
            if tool == 'combined':
                combined.observe(dict(status=status, **progress))
                continue
            friend = progress.get('friend')
            if 'alternate_name' in progress and previous in (('gift_friend', friend), ('gift_pending', friend)):
                items[0]['alternate_name'] = progress['alternate_name']
            # A stopped batch may have identified a friend but never attempted a tap.
            if status == 'gift_friend' and friend:
                visited += 1
                items.appendleft(dict(before=friend, after='', status='checked', ivs=None))
            elif status in PREPARATION and friend and previous == ('gift_friend', friend):
                # Picking a card or sticker is part of the same visit, never a send.
                if 'sticker_attached' in progress:
                    items[0]['sticker_attached'] = progress['sticker_attached']
                continue
            elif status == 'gift_limited' and 'reason' in progress:
                # A reviewed single send can have no visible recipient.
                tapped = previous == ('gift_pending', friend) and (bool(friend) or not batch)
                preparing = friend and previous == ('gift_friend', friend)
                if event.get('action', tool) == tool and (tapped or preparing):
                    pending -= int(tapped)
                    skipped += 1
                    limit_reasons[tool] = progress['reason']
                    items[0].update(status='skipped', after=progress['reason'])
                    if 'sticker_attached' in progress:
                        items[0]['sticker_attached'] = progress['sticker_attached']
            elif status in ('gift_skipped', 'gift_pending'):
                if not friend or previous != ('gift_friend', friend):
                    # Single gifts and older logs have no named visit event.
                    visited += 1
                    fallback = f'Visit {visited}' if batch else ('Recipient not shown' if tool == 'send' else 'Gift')
                    items.appendleft(dict(before=friend or fallback, after='', ivs=None))
                if status == 'gift_skipped':
                    skipped += 1
                    items[0].update(status='skipped', after=progress.get('reason', ''))
                else:
                    pending += 1
                    items[0]['status'] = 'unverified'
                    if 'sticker_attached' in progress:
                        items[0]['sticker_attached'] = progress['sticker_attached']
            elif status == 'gift_unverified' and friend and batch:
                # This visit is finished. An interrupted tap with no outcome stays pending.
                attempted = progress.get('attempted')
                if ((attempted is True and previous == ('gift_pending', friend)) or
                        (attempted is False and tool == 'send' and previous == ('gift_friend', friend))):
                    pending -= int(attempted)
                    unverified += 1
                    items[0].update(status='unverified', after=progress.get('reason', ''),
                                    observed_name=progress.get('observed_name'), attempted=attempted)
            elif status == 'gift_verified':
                # A single outgoing gift may only identify the recipient on the receipt.
                same = previous == ('gift_pending', friend)
                named_later = not batch and tool == 'send' and previous == ('gift_pending', None)
                if same or named_later:
                    pending -= 1
                    changed += 1
                    items[0].update(status='verified', after='Opened' if tool == 'open' else 'Sent')
                    if friend:
                        items[0]['before'] = friend
                    if 'sticker_attached' in progress:
                        items[0]['sticker_attached'] = progress['sticker_attached']
            previous = (status, friend)
            continue

        if status.startswith('skipped'):
            visited += 1
            skipped += 1
            items.appendleft(_rename_item(event, 'skipped'))
        if status not in ('proposed', 'save_pending', 'renamed'):
            previous = None
            continue

        # Only consecutive stages of the same observation can resolve a save.
        key = (event.get('identity'), event.get('old_name'), event.get('new_name'))
        named = all(isinstance(s, str) and s for s in key[1:])
        if not named and status != 'save_pending':
            previous = None
            continue
        proposal = previous == ('proposed', key) and status != 'proposed'
        verified = previous == ('save_pending', key) and status == 'renamed'
        if not (proposal or verified):
            visited += 1
            items.appendleft(_rename_item(event, 'proposed'))
        if status == 'save_pending':
            pending += 1
            items[0]['status'] = 'unverified'
        elif status == 'renamed':
            pending -= int(verified)
            changed += 1
            items[0]['status'] = 'renamed'
        elif preview:
            changed += 1
            items[0]['status'] = 'previewed'
        previous = (status, key)

    if first is None:
        return None
    totals = {}
    if tool == 'combined':
        items = combined.items
        visited, skipped = combined.visited, combined.skipped
        pending, unverified = combined.pending, combined.unverified
        changed = combined.opened + combined.sent
        totals = dict(opened=combined.opened, sent=combined.sent)
        limit_reasons = combined.limit_reasons
    if limit_reasons:
        totals['limits'] = list(limit_reasons)
        if limit_reasons.get('send') == SKIP_LABELS['send', 'out_of_gifts']:
            totals['out_of_gifts'] = True
    # Count logged items before truncation. A visit can end before any action.
    count = visited
    duration = None
    stop_reason = None
    outcome = 'incomplete'
    if terminal:
        outcome = 'completed' if terminal['status'] == 'batch_complete' else 'stopped'
        reason = terminal.get('reason')
        if tool != 'rename' and outcome == 'stopped' and isinstance(reason, str) and reason in STOP_MESSAGES:
            stop_reason = reason
        end = _time(terminal.get('time'))
        if end and end >= first:
            duration = int((end - first).total_seconds())
        # A run can stop mid-visit before any item was logged.
        if type(terminal.get('visited')) is int and terminal['visited'] >= 0:
            visited = terminal['visited']
        if type(terminal.get('skipped')) is int and terminal['skipped'] >= 0:
            skipped = terminal['skipped']
    return dict(id=path.parent.name, time=first.isoformat(), duration=duration,
                tool=tool, preview=preview, sticker=sticker, batch=batch, count=count,
                status='unverified' if pending else outcome, visited=visited,
                skipped=skipped, changed=changed, pending=pending, unverified=unverified,
                stop_reason=stop_reason, items=list(items), **totals)


def read_run(root: Path, run_id: str, *, all_friends=False):
    """Read one local log by its timestamped directory name, never a supplied path."""
    if not isinstance(run_id, str) or not re.fullmatch(r'[0-9]{8}-[0-9]{6}(?:-[a-zA-Z0-9_-]+)?', run_id):
        return None
    directory = root / run_id
    path = directory / 'events.jsonl'
    try:
        if root.is_symlink() or directory.is_symlink() or path.is_symlink() or not path.is_file():
            return None
        return _summary(path, all_friends=all_friends)
    except (OSError, RecursionError, ValueError):
        return None


def recent_runs(root: Path, limit: int = 20) -> list[dict]:
    """Summarize timestamped directories, including legacy names without a suffix."""
    if limit <= 0 or root.is_symlink() or not root.is_dir():
        return []
    result = []
    for directory in sorted(root.iterdir(), reverse=True):
        # A random suffix distinguishes runs started in the same second.
        if len(result) >= limit and directory.name[:15] != result[-1]['id'][:15]:
            break
        summary = read_run(root, directory.name)
        if summary:
            result.append(summary)
    result.sort(key=lambda row: (row['id'][:15], _time(row['time'])), reverse=True)
    return result[:limit]
