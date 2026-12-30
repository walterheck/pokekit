"""Generated Pixel screens and synthetic OCR only, without ADB or Vision."""
import unittest

from PIL import Image, ImageDraw

from gift_screens import (Choice, Friend, close_button, daily_gift_limit, gift_choice, gift_list, identity,
                          named_recipient, out_of_gifts, profile, reward_visible, screen_error, sent_to)
from rename import StopRun


def row(text, x, y, confidence=1):
    return dict(text=text, confidence=confidence,
                bbox=dict(x=x - 60, y=y - 16, width=120, height=32))


def pixel():
    return Image.new('RGB', (1080, 2404), 'white')


def draw_close(image, y=2250, *, light=False, rim=True, cross=True):
    draw = ImageDraw.Draw(image)
    field, ink = ((238, 250, 245), (35, 136, 155)) if light else ((35, 136, 155), (85, 220, 148))
    draw.ellipse((488, y - 52, 592, y + 52), fill=field, outline=ink if rim else field, width=4)
    if cross:
        for dy in (-15, 15):
            draw.line((525, y - dy, 555, y + dy), fill=ink, width=4)


def inventory():
    image = pixel()
    draw = ImageDraw.Draw(image)
    draw.rectangle((65, 700, 260, 850), fill=(75, 135, 205))
    draw.polygon([(65, 850), (140, 740), (260, 850)], fill=(37, 100, 80))
    draw.rectangle((215, 475, 325, 550), fill=(233, 81, 170))
    return image, [row('Which Gift do you want to send?', 540, 275),
                   row('Garden', 255, 960), row('Example City', 255, 1030),
                   row('Other tile', 790, 970)]


def friend_screen(extended=False, glyph='pink', caption=True):
    image = pixel()
    draw_close(image)
    rows = [row('ExampleTrainer', 127, 224), row('Friendship Level', 612, 1319)]
    if extended:
        x, y, label_y = 161, 1650, 1745
        rows.extend([row('Send Gift', x, label_y), row('Battle', 919, 1745),
                     row('Local', 412, 1745), row('Trade', 414, 1787),
                     row('Remote', 668, 1745), row('Trade', 666, 1785)])
    else:
        x, y, label_y = 208, 1670, 1789
        rows.extend([row('Send Gift', x, label_y), row('Trade', 542, 1791), row('Battle', 879, 1791)])
    draw = ImageDraw.Draw(image)
    if glyph:
        color = (226, 65, 162) if glyph == 'pink' else (158, 158, 158)
        draw.rectangle((x - 35, y - 35, x + 35, y + 35), fill=color)
    if caption:
        draw.rectangle((x - 50, label_y - 6, x + 50, label_y + 6), fill=(48, 190, 130))
    return image, rows


class GiftScreenTests(unittest.TestCase):
    def test_daily_notice_requires_action_context_and_consistent_direction(self):
        examples = [
            ('Daily limit reached.', None), ('Daily Gift limit reached!', None),
            ('You’ve reached your daily limit.', None),
            ('You have reached your daily Gift limit.', None),
            ('Daily limit reached. You can open more Gifts tomorrow.', 'open'),
            ('Daily limit reached. Open more gifts tomorrow.', 'open'),
            ('Daily limit reached. Open more tomorrow.', 'open'),
            ('You’ve reached your daily limit for opening Gifts.', 'open'),
            ('You have already opened the maximum number of Gifts today!', 'open'),
            ('Your daily Gift-sending limit has been reached.', 'send'),
            ('You hit the daily limit of Gifts you can send!', 'send'),
            ('You can’t send any more Gifts today.', 'send'),
            ('You cannot open more Gifts today.', 'open'),
        ]
        for text, expected in examples:
            rows = [row(text, 520, 450), row('Send Gift', 208, 1789)]
            self.assertTrue(screen_error(rows))
            for action in ['open', 'send', None, 'combined']:
                with self.subTest(text=text, action=action):
                    self.assertEqual(daily_gift_limit(rows, action),
                                     action in ('open', 'send') and expected in (action, None))
                    self.assertFalse(out_of_gifts(rows))

    def test_daily_notice_wraps_only_across_neighboring_confident_lines(self):
        first = row('You have reached your daily', 540, 500)
        second = row('limit for opening Gifts!', 540, 550)
        self.assertTrue(daily_gift_limit([second, row('OPEN', 540, 2081), first], 'open'))
        for bad in [row(second['text'], 540, 900), row(second['text'], 900, 550),
                    row(second['text'], 540, 550, .89)]:
            self.assertFalse(daily_gift_limit([first, bad], 'open'))
        rows = [row('Daily limit reached!', 540, 500), row('You can send more', 540, 540),
                row('Gifts tomorrow.', 550, 580)]
        self.assertTrue(daily_gift_limit(rows, 'send'))
        self.assertFalse(daily_gift_limit(rows, 'open'))
        rows[1]['confidence'] = .6
        self.assertFalse(daily_gift_limit(rows, 'send'))

    def test_explicit_outgoing_stock_notice_only(self):
        for text in ['You have no Gifts.', 'You don’t have any Gifts!', 'You have no more Gifts to send.',
                     'You’re out of Gifts!', 'No Gifts to send.', 'You have run out of Gifts.',
                     "You don't have any Gifts. Visit PokéStops to collect more!",
                     'You have no Gifts! Spin Photo Discs at PokéStops and Gyms to get more Gifts.']:
            rows = [row(text, 545, 445)]
            with self.subTest(text=text):
                self.assertTrue(out_of_gifts(rows))
                self.assertTrue(screen_error(rows))
                self.assertFalse(daily_gift_limit(rows, 'send'))
                rows[0]['confidence'] = .7
                self.assertFalse(out_of_gifts(rows))
        lines = [row("You don't have", 540, 500), row('any Gifts to send.', 542, 550)]
        self.assertTrue(out_of_gifts(lines[::-1]))
        self.assertFalse(out_of_gifts([*lines, row('5 Gifts', 540, 750)]))
        self.assertFalse(out_of_gifts([row('You have no Gifts', 540, 500), row('to open.', 542, 550)]))
        self.assertFalse(out_of_gifts([row('No gifts to send', 540, 500), row('to this trainer.', 542, 550)]))
        self.assertFalse(out_of_gifts([]))
        self.assertFalse(out_of_gifts(inventory()[1]))

    def test_ambiguous_messages_never_imply_a_daily_limit_or_empty_inventory(self):
        for text in ['Daily limit', 'GO Pass daily limit reached', 'You reached the daily trade limit',
                     'Maximum number of gifts', 'You may only send one Gift per friend per day.',
                     'You already sent a Gift to this friend today.', 'You can’t send any more Gifts to Robin today.',
                     'You have no more Gifts to open.', 'No more gifts', 'No Gifts', 'Your bag is full',
                     'You have no Gifts to send to this friend.', 'You have no more Gifts to send today.',
                     'You have reached your daily limit for collecting Gifts.']:
            with self.subTest(text=text):
                rows = [row(text, 540, 500)]
                self.assertFalse(daily_gift_limit(rows, 'open'))
                self.assertFalse(daily_gift_limit(rows, 'send'))
                self.assertFalse(out_of_gifts(rows))

    def test_conflicting_notices_or_dialogs_still_block(self):
        for conflict in ['OK', 'Try again', 'Unable to send', 'Full', 'Gift sent!', 'Gift opened!',
                         'GO Pass', 'You can open more Gifts tomorrow.', 'Daily limit reached.']:
            with self.subTest(conflict=conflict):
                extra = row(conflict, 540, 950)
                self.assertFalse(daily_gift_limit([row('Daily limit reached.', 540, 500), extra], 'send'))
                self.assertFalse(out_of_gifts([row('You have no gifts!', 540, 500), extra]))
        self.assertFalse(daily_gift_limit([row('Daily limit reached.', 540, 500, .89)], 'open'))

    def test_qualified_notice_is_not_a_global_limit_even_if_last_line_is_uncertain(self):
        for first, last in [('Daily limit reached', 'for trades.'),
                            ('You have no more Gifts to send', 'to Rosie.')]:
            for confidence in [1, .7]:
                rows = [row(first, 510, 478), row(last, 530, 524, confidence)]
                self.assertFalse(daily_gift_limit(rows, 'open'))
                self.assertFalse(daily_gift_limit(rows, 'send'))
                self.assertFalse(out_of_gifts(rows))
                self.assertTrue(screen_error(rows))

    def test_uncertain_split_inventory_notice_blocks_disabled_control_as_evidence(self):
        image, rows = friend_screen(glyph='grey', caption=False)
        refused = rows + [row('You already sent a Gift to this friend today.', 540, 410)]
        self.assertFalse(daily_gift_limit(refused, 'send'))
        self.assertTrue(screen_error(refused))
        for first, last in [('You have no', 'Gifts to send!'), ('Out of', 'Gifts.')]:
            entries = [row(last, 540, 430, .7), *rows, row(first, 540, 380)]
            self.assertFalse(out_of_gifts(entries))
            self.assertTrue(screen_error(entries))
            with self.assertRaises(StopRun):
                profile(image, entries)

    def test_closing_an_empty_inventory_needs_header_and_verified_x(self):
        image, rows = inventory()
        empty = rows[:1]
        with self.assertRaises(StopRun):
            gift_list(image, empty)
        draw_close(image)
        self.assertAlmostEqual(gift_list(image, empty).close[1], 2250, delta=2)
        for bad in [[], [dict(rows[0], confidence=.8)], [row(rows[0]['text'], 540, 420)],
                    [*empty, row('OK', 540, 1520)], [*empty, row('Send Gift', 208, 1789)]]:
            with self.assertRaises(StopRun):
                gift_list(image, bad)

    def test_close_disk_tracks_center_in_both_palettes(self):
        for light, y in [(True, 2190), (False, 2250)]:
            with self.subTest(light=light):
                image = pixel()
                draw_close(image, y, light=light)
                x, measured_y = close_button(image)
                self.assertEqual(x, 540)
                self.assertAlmostEqual(measured_y, y, delta=2)

    def test_close_requires_one_complete_cross_and_rim(self):
        for options in [dict(rim=False), dict(cross=False), dict(light=True, rim=False),
                        dict(light=True, cross=False)]:
            image = pixel()
            draw_close(image, **options)
            with self.subTest(options=options), self.assertRaises(StopRun):
                close_button(image)
        image = pixel()
        draw_close(image, 2175)
        draw_close(image, 2284, light=True)
        with self.assertRaises(StopRun):
            close_button(image)

    def test_first_complete_gift_tile_and_stable_text_key(self):
        image, rows = inventory()
        expected = Choice((276, 760), ('Example City', 'Garden'))
        self.assertEqual(gift_choice(image, rows), expected)
        self.assertEqual(gift_choice(image, rows[::-1]), expected)
        rows[1] = row('Museum', 255, 960)
        self.assertNotEqual(gift_choice(image, rows).key, expected.key)

    def test_missing_ribbon_picture_or_paper_rejects_inventory(self):
        for box, fill in [((200, 465, 350, 600), 'white'), ((65, 700, 260, 850), 'white'),
                          ((65, 700, 260, 850), (75, 135, 205)),
                          ((365, 705, 464, 835), 'black')]:
            image, rows = inventory()
            ImageDraw.Draw(image).rectangle(box, fill=fill)
            with self.subTest(box=box), self.assertRaises(StopRun):
                gift_choice(image, rows)

    def test_reject_partial_inventory_or_obscured_header(self):
        image, rows = inventory()
        for bad in [rows[1:], rows + [rows[0]], [dict(rows[0], confidence=.8), *rows[1:]],
                    [row(rows[0]['text'], 540, 400), *rows[1:]], rows[:2] + rows[3:],
                    [rows[0], dict(rows[1], confidence=.8), *rows[2:]],
                    rows + [row('Add Sticker', 589, 1852)]]:
            with self.subTest(rows=bad), self.assertRaises(StopRun):
                gift_choice(image, bad)

    def test_send_enabled_disabled_and_indeterminate_in_both_trade_layouts(self):
        for extended, point in [(False, (208, 1670)), (True, (161, 1650))]:
            for glyph, caption, target, disabled in [('pink', True, point, False), ('grey', False, None, True),
                                                     ('pink', False, None, False), ('grey', True, None, False),
                                                     (None, False, None, False)]:
                with self.subTest(extended=extended, glyph=glyph, caption=caption):
                    actual = profile(*friend_screen(extended, glyph, caption))
                    self.assertEqual(actual, Friend('ExampleTrainer', target, disabled))

    def test_uncertain_friend_or_mixed_layout_never_yields_target(self):
        image, rows = friend_screen(extended=True)
        for bad in [rows[1:], rows + [rows[0]], [dict(rows[0], confidence=.89), *rows[1:]],
                    [rows[0], *rows[2:]], rows + [rows[-1]], rows[:-1], rows[:-2] + rows[-1:],
                    [*rows[:2], row('Send Gift', 208, 1789), *rows[3:]],
                    [*rows[:2], dict(rows[2], confidence=.89), *rows[3:]],
                    rows + [row('Greetings from', 660, 890)]]:
            with self.subTest(rows=bad), self.assertRaises(StopRun):
                profile(image, bad)
        ImageDraw.Draw(image).rectangle((475, 2110, 605, 2350), fill='white')
        with self.assertRaises(StopRun):
            profile(image, rows)

    def test_address_moves_up_with_sticker_picker(self):
        def card(top):
            return [row('Greetings from', 662, top), row('Garden', 745, top + 55),
                    row('Example City', 740, top + 120), row('Photo text', 220, top + 75)]
        original = identity(card(890))
        shifted = card(440) + [row('Recently Received', 182, 1476)]
        self.assertEqual(original, ('Example City', 'Garden'))
        self.assertEqual(identity(shifted[::-1]), original)
        shifted[1] = row('Museum', 745, 495)
        self.assertNotEqual(identity(shifted), original)
        for bad in [shifted[1:], shifted[:1], shifted + [shifted[0]],
                    [dict(shifted[0], confidence=.88), *shifted[1:]],
                    [*shifted[:2], dict(shifted[2], confidence=.88)]]:
            with self.subTest(rows=bad), self.assertRaises(StopRun):
                identity(bad)

    def test_limits_dialogs_and_wrong_resolution_prevent_input(self):
        for reader, (image, rows) in [(profile, friend_screen()), (gift_choice, inventory())]:
            self.assertIsNone(screen_error(rows))
            with self.assertRaises(StopRun):
                reader(image.resize((720, 1600)), rows)
            for message in ['Daily limit reached', 'Your bag is full', 'No more gifts', 'Try again', 'OK', 'Cancel']:
                blocked = rows + [row(message, 500, 1400, confidence=.6)]
                with self.subTest(reader=reader.__name__, message=message):
                    self.assertTrue(screen_error(blocked))
                    with self.assertRaises(StopRun):
                        reader(image, blocked)
        with self.assertRaises(StopRun):
            close_button(Image.new('RGB', (720, 1600)))

    def test_receipt_must_be_unambiguous_and_on_the_right_friend(self):
        message = row('You sent a Gift to ExampleTrainer!', 540, 500)
        self.assertTrue(sent_to([message, row('Send Gift', 208, 1789)], 'ExampleTrainer'))
        self.assertFalse(sent_to([message], 'AnotherFriend'))
        self.assertFalse(sent_to([message, row('Error', 540, 550)], 'ExampleTrainer'))
        self.assertFalse(sent_to([dict(message, confidence=.6)], 'ExampleTrainer'))

    def test_extract_only_explicit_unambiguous_single_send_recipient(self):
        message = row('You sent a Gift to ExampleTrainer!', 540, 500)
        self.assertEqual(named_recipient([message]), 'ExampleTrainer')
        self.assertEqual(named_recipient([row('Gift sent to Renée0!', 540, 500)]), 'Renée0')
        for rows in ([dict(message, confidence=.5)], [message, message], [row('Gift sent!', 540, 500)],
                     [message, row('Send', 540, 2062)], [message, row('Daily limit reached', 540, 800)],
                     [row('Gift sent to Example Park!', 540, 500)], [row('ExampleTrainer', 127, 224)]):
            with self.subTest(rows=rows):
                self.assertIsNone(named_recipient(rows))

    def test_reward_requires_item_and_count_in_the_same_region(self):
        item = row('Stardust', 540, 1150)
        count = row('+100', 540, 1250)
        self.assertTrue(reward_visible([item, count]))
        self.assertTrue(reward_visible([row('Poké Ball ×5', 540, 1000)]))
        for invalid in [[item], [count], [item, row('+100', 500, 300)],
                        [item, count, row('OPEN', 540, 2081)], [item, dict(count, confidence=.4)]]:
            self.assertFalse(reward_visible(invalid))
