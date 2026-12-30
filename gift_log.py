"""Fields shared by the gift runner, live display and local run history."""

PREPARATION = {'gift_dismiss', 'gift_pick', 'gift_sticker', 'gift_ready'}
FRIEND_EVENTS = PREPARATION | {'gift_friend', 'gift_pending', 'gift_verified', 'gift_skipped',
                               'gift_limited', 'gift_unverified'}
BATCH_TOOLS = ('open', 'send', 'combined')
SKIP_LABELS = {
    ('open', 'no_gift'): 'No incoming postcard was visible',
    ('send', 'not_eligible'): 'The Send Gift button was disabled',
    ('send', 'name_mismatch'): 'Could not verify the recipient after opening',
    ('open', 'daily_limit'): 'Daily opening limit reached',
    ('send', 'daily_limit'): 'Daily sending limit reached',
    ('send', 'out_of_gifts'): 'No gifts left to send',
}

# Only known messages can be copied from saved logs to the history panel.
NAME_MISMATCH = 'The returning profile name did not match the expected trainer.'
NO_PROFILE = 'The app could not read the returning friend profile.'
NO_REWARD = 'The app saw the expected friend but no reward or opening confirmation.'
NO_SEND_CONFIRMATION = 'The app saw the expected friend but could not confirm the gift was sent.'
UNSTABLE_PROFILE = 'The app could not confirm the same friend on two consecutive screens.'
LIMIT_RECOVERY = 'Could not safely return to the friend after the gift notice. Check the phone.'
CONFLICTING_RESULT = 'The game showed both a gift confirmation and a limit. Check the phone.'
STOP_MESSAGES = {
    NAME_MISMATCH, NO_PROFILE, NO_REWARD, NO_SEND_CONFIRMATION, UNSTABLE_PROFILE,
    LIMIT_RECOVERY, CONFLICTING_RESULT,
    'Unknown screen after swiping. Check the phone.',
    'Unverified gift. Check the current friend before starting again.',
    'A limit or game error is visible. Check your bag and gift availability.',
    'A dialog interrupted the gift run. Check the phone.',
    'Cannot determine whether this friend can receive a gift.',
    'No clear gift to select. Check the gift inventory.',
    'No matching postcard with a readable sticker stack. Nothing sent.',
    'Could not verify the sticker on the same postcard. Nothing sent.',
    'Gift batch stopped',
}


def trainer_name(name):
    if isinstance(name, str) and name.isprintable() and 0 < len(name.strip()) <= 64:
        return name.strip()
    return None


def same_trainer(expected, observed):
    """Compare two readings within one visit. Never use this as a global name key."""
    if not expected or not observed or len(expected) != len(observed):
        return False
    if expected == observed:
        return True
    changes = 0
    for left, right in zip(expected, observed):
        if left == right:
            continue
        if left + right not in {'O0', '0O', 'o0', '0o', 'I1', '1I', 'i1', '1i'}:
            return False
        changes += 1
    return changes <= 2 and len(expected) - changes >= 3


def gift_progress(tool, event):
    """Keep the trainer and observed sticker state separate from the batch options."""
    fields = {}
    status = event.get('status')
    if status in FRIEND_EVENTS:
        if tool == 'combined' and status != 'gift_friend' and event.get('action') in ('open', 'send'):
            tool = fields['action'] = event['action']
        friend = trainer_name(event.get('friend'))
        if friend:
            fields['friend'] = friend
            alternate = trainer_name(event.get('alternate_name'))
            if alternate != friend and same_trainer(friend, alternate):
                fields['alternate_name'] = alternate
    if tool == 'send' and status in ('gift_ready', 'gift_pending', 'gift_verified', 'gift_limited', 'gift_unverified'):
        if type(event.get('sticker_attached')) is bool:
            fields['sticker_attached'] = event['sticker_attached']
    reason = event.get('reason')
    limited = status == 'gift_limited' and reason in ('daily_limit', 'out_of_gifts')
    if (status == 'gift_skipped' or limited) and isinstance(reason, str) and (tool, reason) in SKIP_LABELS:
        fields['reason'] = SKIP_LABELS[tool, reason]
    if status == 'gift_unverified' and reason == 'name_mismatch':
        fields['reason'] = 'Trainer names did not match.'
        observed = trainer_name(event.get('observed_name'))
        if observed:
            fields['observed_name'] = observed
        if type(event.get('attempted')) is bool:
            fields['attempted'] = event['attempted']
    return fields
