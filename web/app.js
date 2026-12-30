'use strict';

const $ = id => document.getElementById(id);
const tools = {
  rename: {title: 'IV Renamer', icon: 'tag'},
  open: {title: 'Open gifts', icon: 'box'},
  send: {title: 'Send gifts', icon: 'mail'},
  combined: {title: 'Open & send', icon: 'exchange'},
};
const state = {
  tool: 'rename', phones: [], serial: '', connected: false, stop: false,
  busy: false, online: false, job: null, dismissed: '', review: null,
  runs: [], limit: 20, examples: [], example: 0,
};

function el(tag, text = '', className = '') {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

function icon(name) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  const use = document.createElementNS(ns, 'use');
  svg.setAttribute('class', 'icon');
  svg.setAttribute('aria-hidden', 'true');
  use.setAttribute('href', '/icons.svg#' + name);
  svg.append(use);
  return svg;
}

function button(label, fn, className = 'primary') {
  const node = el('button', label, className);
  node.onclick = fn;
  return node;
}

async function api(path, body = {}) {
  const response = await fetch('/api/' + path, {
    method: 'POST', headers: {'Content-Type': 'application/json', 'X-PokeKit': '1'},
    body: JSON.stringify(body),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || 'Could not complete the request.');
  return result;
}

function alertUser(message = '') {
  $('run-alert').textContent = message;
  $('run-alert').hidden = !message;
}

function showDialog(title, ...children) {
  $('dialog-title').textContent = title;
  $('content').replaceChildren(...children);
  if (!$('dialog').open) $('dialog').showModal();
}
$('close').onclick = () => $('dialog').close();
$('dialog').onclick = e => {
  if (e.target === $('dialog')) {
    const {left, top, right, bottom} = $('dialog').getBoundingClientRect();
    if (e.clientX < left || e.clientX > right || e.clientY < top || e.clientY > bottom) $('dialog').close();
  }
};

$('help').onclick = () => showDialog('Quick guide',
  el('h3', 'Connect the Pixel'),
  el('p', 'Enable USB debugging and authorize this Mac. Use Pokémon GO in English, in portrait at 1080 × 2404. Click the device in the header to check setup.'),
  el('h3', 'Rename Pokémon'),
  el('p', 'Open a detail page in your chosen storage order. Preview runs the appraisal and swipes through cards without saving. Rename saves verified proposals. The limit includes skips.'),
  el('h3', 'Open and send gifts'),
  el('p', 'Choose your friend order on the phone and open the first friend. Open & send checks for a gift in each direction before swiping left. You can include a sticker with each send. Open gifts and Send gifts also let you review a single postcard manually.'),
  el('h3', 'Stop a run'),
  el('p', 'Use Stop run before closing this tab. The local process can keep running after you close the browser. You can also create STOP in the project folder.'),
  el('p', 'Keep the phone untouched while a run is active. Review unverified actions on your phone before starting again.'));

async function refreshDevices() {
  try {
    state.phones = await api('devices');
    state.deviceError = '';
  } catch (error) {
    state.phones = [];
    state.deviceError = error.message;
  }
  if (!state.serial && state.phones.length === 1 && state.phones[0].state === 'device') {
    state.serial = state.phones[0].serial;
  }
  const phone = state.phones.find(p => p.serial === state.serial);
  state.connected = phone?.state === 'device';
  $('device').classList.toggle('connected', state.connected);
  $('model').textContent = state.connected ? phone.model : state.phones.length ? 'Select phone' : 'No phone connected';
  if (!state.connected) clearCard();
  controls();
}

function devicePanel() {
  const select = el('select');
  select.setAttribute('aria-label', 'Android device');
  select.add(new Option('Local checks only', ''));
  for (const phone of state.phones) {
    const name = phone.model + (state.phones.length > 1 ? ' · ' + phone.serial : '');
    const option = new Option(name + (phone.state === 'device' ? '' : ' · ' + phone.state), phone.serial);
    option.disabled = phone.state !== 'device';
    select.add(option);
  }
  select.value = state.connected ? state.serial : '';
  const check = button('Run setup check', async () => {
    const output = el('div', '', 'muted');
    output.id = 'checks';
    output.setAttribute('role', 'status');
    output.textContent = 'Checking local tools' + (select.value ? ' and Pokémon detail screen…' : '…');
    $('checks')?.remove();
    $('content').append(output);
    clearCard();
    state.busy = true;
    select.disabled = check.disabled = refresh.disabled = true;
    controls();
    try {
      const result = await api('check', {serial: select.value});
      output.replaceChildren();
      for (const row of result.checks) {
        const node = el('div', '', 'check');
        node.append(el('span', row.status, 'pill ' + row.status), el('span', row.text));
        output.append(node);
      }
    } catch (error) {
      output.textContent = error.message;
    } finally {
      state.busy = false;
      select.disabled = check.disabled = refresh.disabled = false;
      controls();
    }
  });
  const refresh = button('Refresh devices', async () => {
    refresh.disabled = true;
    await refreshDevices();
    if ($('dialog').open && refresh.isConnected) devicePanel();
  }, 'link');
  refresh.prepend(icon('refresh'));
  select.onchange = () => {
    if (select.value) {
      clearCard();
      state.serial = select.value;
      refreshDevices();
    }
    $('checks')?.remove();
  };
  select.disabled = check.disabled = state.job?.active || state.busy;
  const intro = state.deviceError || (state.phones.length
    ? 'A connected phone is authorized over USB. The setup check also looks for an open Pokémon detail page. Gift scans check their own screen.'
    : 'Connect an unlocked Pixel over USB, enable USB debugging and authorize this Mac. You can still check local tools.');
  showDialog('Device setup', el('p', intro), select, check, refresh);
}
$('device').onclick = devicePanel;

function isPreview() { return $('rename-form').elements.mode.value === 'preview'; }

function controls() {
  const running = Boolean(state.job?.active);
  const blocked = running || state.busy;
  const disabled = blocked || !state.connected || state.stop || !state.online;
  $('active-run').hidden = !running || !historyPage();
  $('options').disabled = blocked;
  $('gift-options').disabled = blocked;
  $('friends').disabled = $('all-friends').checked;
  $('less').disabled = $('friends').disabled || $('friends').valueAsNumber <= 1;
  $('more-friends').disabled = $('friends').disabled || $('friends').valueAsNumber >= 1000;
  $('start-batch').hidden = running || !$('automatic').checked;
  $('start-batch').disabled = disabled;
  $('stop-batch').hidden = !running;
  $('stop-batch').disabled = state.job?.stopping || state.busy;
  $('batch-hint').querySelector('span').textContent = running ? 'Leave your phone untouched until the run stops.'
    : !state.connected ? 'Connect an authorized Android phone to start.'
    : 'Open the first friend in your chosen order.';
  $('start').hidden = running;
  $('start').disabled = disabled;
  $('stop').hidden = !running;
  $('stop').disabled = state.job?.stopping || state.busy;
  $('scan').disabled = disabled;
  $('confirm-gift').disabled = disabled || !$('approved').checked || !state.review || !$('postcard').naturalWidth;
  for (const tab of document.querySelectorAll('[data-tool]')) {
    tab.disabled = blocked && tab.dataset.tool !== state.tool;
  }
  const current = running ? state.job.preview : isPreview();
  $('verify-row').hidden = current;
  $('start').replaceChildren(icon('play'), current ? 'Start preview' : 'Start rename');
  $('start-hint').textContent = running ? 'Leave your phone untouched until the run stops.'
    : !state.connected ? 'Connect an authorized Android phone to start.'
    : $('continuous').checked ? 'The run will wait for a Pokémon detail page.'
    : 'Open the first Pokémon’s detail page on your phone.';
  $('limit').disabled = $('unlimited').checked;
  $('decrement').disabled = $('limit').disabled || $('limit').valueAsNumber <= 1;
  $('increment').disabled = $('limit').disabled || $('limit').valueAsNumber >= 10000;
}

function chooseTool(tool) {
  if (tool !== state.tool) {
    clearCard();
    alertUser();
    state.tool = tool;
    if (state.job && !state.job.active) state.dismissed = state.job.id;
  }
  for (const tab of document.querySelectorAll('[data-tool]')) {
    tab.setAttribute('aria-pressed', String(tab.dataset.tool === tool));
  }
  $('rename').hidden = tool !== 'rename';
  $('gifts').hidden = tool === 'rename';
  $('gift-mode').hidden = tool === 'combined';
  if (tool === 'combined') $('automatic').checked = true;
  if (tool === 'rename') renderPanels();
  else giftInstructions();
  controls();
}

function renderExample() {
  const sample = state.examples[state.example];
  if (!sample) return;
  $('before').textContent = sample.name;
  $('after').textContent = sample.after;
  document.querySelectorAll('.stat').forEach((stat, index) => {
    const value = sample.ivs[index];
    const bars = Array.from({length: 15}, (_, i) => el('span', '', i < value ? 'filled' : ''));
    stat.querySelector('.track').replaceChildren(...bars);
    stat.querySelector('b').textContent = value;
  });
}
$('shuffle').onclick = () => {
  state.example = (state.example + 1) % (state.examples.length || 1);
  renderExample();
};
$('increment').onclick = () => { $('limit').stepUp(); controls(); };
$('decrement').onclick = () => { $('limit').stepDown(); controls(); };
$('options').oninput = controls;
$('less').onclick = () => { $('friends').stepDown(); controls(); };
$('more-friends').onclick = () => { $('friends').stepUp(); controls(); };
$('gift-options').oninput = controls;

$('rename-form').onsubmit = event => {
  event.preventDefault();
  if ($('start').disabled) return;
  const settings = {serial: state.serial, preview: isPreview(), continuous: $('continuous').checked,
    limit: $('unlimited').checked ? null : $('limit').valueAsNumber, verify: $('verify').value};
  const start = async () => {
    $('dialog').close();
    alertUser();
    state.busy = true;
    controls();
    try {
      const job = await api('rename', {...settings, confirm: !settings.preview});
      showJob(job);
    } catch (error) {
      alertUser(error.message);
    } finally {
      state.busy = false;
      controls();
    }
  };
  if (settings.preview) return start();
  const buttons = el('div', '', 'confirm-row');
  buttons.append(button('Cancel', () => $('dialog').close(), 'secondary'), button('Save nicknames', start));
  const scope = settings.limit ? 'Visit up to ' + settings.limit + ' Pokémon.' : 'There is no visit limit.';
  const duration = settings.continuous ? ' Continuous mode will wait for new batches until stopped or the limit is reached.' : '';
  showDialog('Save nicknames on your phone?', el('p', scope + duration),
    el('p', 'This changes eligible names in Pokémon GO on ' + $('model').textContent +
      '. Keep the phone available while the run is active. Existing custom names are skipped.'), buttons);
};

$('stop-batch').onclick = $('stop').onclick = async () => {
  $('stop-batch').disabled = $('stop').disabled = true;
  try {
    showJob(await api('stop', {id: state.job.id}));
  } catch (error) {
    alertUser(error.message);
  }
};
$('dismiss').onclick = () => { state.dismissed = state.job.id; showJob(state.job); };

function counts(target, tool, preview, {visited, changed, opened, sent, skipped}, unverified) {
  target.replaceChildren();
  const action = {open: 'Opened', send: 'Sent', rename: preview ? 'Previewed' : 'Renamed'}[tool];
  const values = tool === 'combined'
    ? [['Friends', visited], ['Opened', opened], ['Sent', sent], ['Skipped', skipped]]
    : [[tool === 'rename' ? 'Visited' : 'Friends', visited], [action, changed], ['Skipped', skipped]];
  if (tool !== 'rename' && unverified) values.push(['Unverified', unverified]);
  for (const [label, value] of values) {
    const node = el('span', label);
    if (label === 'Unverified') node.className = 'uncertain';
    if (label === 'Skipped' && tool === 'combined') node.title = 'Friends with both actions skipped';
    node.prepend(el('b', value || 0));
    target.append(node);
  }
}

function duration(seconds) {
  if (seconds == null) return '—';
  const mins = Math.floor(seconds / 60);
  return (mins ? mins + 'm ' : '') + seconds % 60 + 's';
}

const labels = {
  starting: 'Connecting to the phone', started: 'Run started', proposed: 'Proposed', renamed: 'Verified',
  restoring_app: 'Opening Pokémon GO', app_restored: 'Pokémon GO is open', save_pending: 'Saving',
  verification_fallback: 'Checking in the editor', waiting_detail: 'Waiting for a Pokémon detail page',
  detail_ready: 'Detail page ready', paused: 'Control released. Open a different Pokémon.',
  retry_read: 'Reading again', retry_appraisal: 'Reading appraisal again',
  batch_complete: 'Run complete', stopped: 'Stopped', skipped: 'Kept existing nickname',
  skipped_unreadable: 'Skipped unreadable detail', skipped_gender: 'Skipped unclear gender',
  skipped_recovery: 'Skipped during recovery', skipped_appraisal: 'Skipped unclear appraisal',
  gift_friend: 'Checking friend', gift_pick: 'Choosing a gift', gift_sticker: 'Choosing a sticker',
  gift_ready: 'Postcard ready to send',
  gift_pending: 'Waiting for gift confirmation', gift_verified: 'Gift verified',
  gift_limited: 'Checking the friend after the gift notice',
  gift_unverified: 'Trainer names did not match. Visit marked unverified.',
  gift_skipped: 'Skipped this friend', gift_swipe: 'Swiping to the next friend',
  gift_dismiss: 'Closing the incoming card without opening it',
};

function renderPanels() {
  const gift = state.tool !== 'rename';
  const single = $('single').checked;
  const visible = state.job && state.job.id !== state.dismissed && state.job.tool === state.tool;
  $('example').hidden = !!visible;
  $('plan').hidden = single || !!visible;
  $('postcard-panel').hidden = !single || !!visible;
  $('live').hidden = !visible;
  if (visible && $('live').parentNode !== $(gift ? 'gifts' : 'rename')) {
    $(gift ? 'gifts' : 'rename').append($('live'));
  }
}

function friendRow(tool, {friend, status, reason, time, sticker_attached: attached,
                          alternate_name: alternate, observed_name: observed, attempted}) {
  const row = el('div', '', 'event friend-row');
  if (time) row.append(el('time', new Date(time).toLocaleTimeString([], {hour12: false})));
  const detail = el('div');
  detail.append(el('strong', friend));
  if (alternate) detail.append(el('small', 'Also read as ' + alternate));
  if (status === 'unverified' && reason) {
    const mismatch = observed ? 'Name mismatch. Profile showed ' + observed + '.' : reason;
    detail.append(el('small', mismatch + (attempted === false ? ' No gift sent.' : '')));
  }
  if (status === 'skipped') {
    detail.append(el('small', reason || 'Skip reason unavailable'));
  }
  if (tool === 'send' && typeof attached === 'boolean') {
    detail.append(el('small', attached ? 'Sticker attached' : 'No sticker'));
  } else if (tool === 'send' && attempted !== false && ['verified', 'unverified'].includes(status)) {
    detail.append(el('small', 'Sticker status unavailable'));
  }
  const label = {verified: tool === 'send' ? 'Sent' : 'Opened', skipped: 'Skipped', unverified: 'Unverified',
    checked: 'Checked', checking: 'Checking', preparing: 'Preparing', opening: 'Opening', sending: 'Sending'}[status];
  row.append(detail, el('span', label, 'pill ' + (status === 'verified' ? 'completed' : status)));
  return row;
}

function combinedRow(item, runStatus) {
  const active = runStatus === 'active';
  const row = el('div', '', 'event friend-row');
  const detail = el('div');
  const heading = el('div', '', 'visit-heading');
  heading.append(el('strong', item.before));
  detail.append(heading);
  if (item.alternate_name) detail.append(el('small', 'Also read as ' + item.alternate_name));
  if (!item.open) heading.append(el('span', active ? 'Checking' : 'Checked', 'pill checking'));
  for (const action of ['open', 'send']) {
    const result = item[action];
    if (!result) {
      if (item.open && !active) detail.append(el('small', 'Send not started'));
      break;
    }
    const send = action === 'send';
    const name = send ? 'Send' : 'Open';
    let status = result.status;
    if (status === 'pending') status = active ? (send ? 'sending' : 'opening') : 'unverified';
    const label = {verified: send ? 'Sent' : 'Opened', skipped: name + ' skipped',
      unverified: name + ' unverified', checked: runStatus === 'stopped' ? 'Send stopped' : 'Preparing',
      opening: 'Opening', sending: 'Sending'}[status];
    heading.append(el('span', label, 'pill ' + (status === 'verified' ? 'completed' : status)));
    if (result.observed_name) detail.append(el('small', 'Name mismatch. Profile showed ' + result.observed_name + '.'));
    else if (result.reason) detail.append(el('small', result.reason));
    if (send && typeof result.sticker_attached === 'boolean') {
      detail.append(el('small', result.sticker_attached ? 'Sticker attached' : 'No sticker'));
    }
  }
  row.append(detail);
  return row;
}

function liveRows(job) {
  if (job.tool === 'combined') return (job.items || []).map(item => combinedRow(item, job.active ? 'active' : job.status));
  const rows = [];
  const friends = new Set();
  const preparing = job.active ? 'preparing' : 'checked';
  const stages = {gift_friend: job.active ? 'checking' : 'checked', gift_dismiss: preparing,
    gift_pick: preparing, gift_sticker: preparing, gift_ready: preparing,
    gift_pending: job.active ? (job.tool === 'send' ? 'sending' : 'opening') : 'unverified',
    gift_verified: 'verified', gift_skipped: 'skipped', gift_limited: 'skipped', gift_unverified: 'unverified'};
  for (const event of job.events) {
    if (event.friend && stages[event.status]) {
      // Events arrive newest first. Show each friend's latest result once.
      if (friends.has(event.friend)) continue;
      friends.add(event.friend);
      rows.push(friendRow(job.tool, {...event, status: stages[event.status]}));
      continue;
    }
    if (event.status === 'gift_swipe') continue;
    const row = el('div', '', 'event');
    const names = event.old_name ? ' · ' + event.old_name + ' → ' + event.new_name : '';
    const reason = event.reason ? ' · ' + event.reason : '';
    row.append(el('time', new Date(event.time).toLocaleTimeString([], {hour12: false})),
      el('span', (labels[event.status] || 'Reading') + names + reason));
    rows.push(row);
  }
  return rows;
}

function limitMessage(run) {
  if (!run.limits?.length) return '';
  const messages = run.limits.map(action => action === 'open' ? 'Daily opening limit reached.'
    : run.out_of_gifts ? 'No gifts left to send.' : 'Daily sending limit reached.');
  if ((run.active || run.status === 'active') && run.tool === 'combined' && run.limits.length === 1) {
    messages.push(run.limits.includes('open') ? 'Continuing with sending only.' : 'Continuing with opening only.');
  }
  return messages.join(' ');
}

function showJob(job) {
  const previous = state.job;
  state.job = job;
  if (job?.active && previous?.id !== job.id) {
    if (job.tool === 'rename') {
      $('rename-form').elements.mode.value = job.preview ? 'preview' : 'apply';
      $('continuous').checked = job.continuous;
      $('verify').value = job.verify;
      $('unlimited').checked = job.limit == null;
      $('limit').value = job.limit ?? 10;
    } else {
      $('automatic').checked = true;
      $('all-friends').checked = job.limit == null;
      $('friends').value = job.limit ?? 10;
      $('sticker').checked = job.sticker;
    }
    chooseTool(job.tool);
  }
  renderPanels();
  if (!job || $('live').hidden) return;
  const gift = job.tool !== 'rename';
  $('runtime').textContent = duration(job.seconds);
  $('live-title').textContent = job.stopping ? 'Stopping safely…'
    : (gift ? 'Gift batch' : job.preview ? 'Preview' : 'Rename') + (job.active ? ' in progress' : ' results');
  $('dismiss').hidden = job.active;
  const c = job.counts;
  const unresolved = (c.unverified || 0) + (job.pending && !job.active ? 1 : 0);
  counts($('counts'), job.tool, job.preview,
    gift ? c : {...c, changed: job.preview ? c.previewed : c.renamed}, unresolved);
  const limits = limitMessage(job);
  $('run-limits').textContent = limits;
  $('run-limits').hidden = !limits || limits === job.message + '.';
  const action = job.events[0]?.action;
  const stage = job.status === 'gift_pending' && action ? (action === 'open' ? 'Opening gift…' : 'Sending gift…')
    : job.status === 'gift_skipped' && action ? job.events[0].reason
    : labels[job.status];
  $('run-message').textContent = job.pending && !job.active
    ? (gift ? (job.message || 'Gift outcome unclear.') + ' Check the phone before restarting.' : 'Unverified save. Check the last Pokémon before restarting.')
    : job.status === 'paused' ? labels.paused : job.message || stage || 'Running…';
  $('log').replaceChildren(...liveRows(job));
  if (!job.active && (previous?.active || previous?.id !== job.id)) loadHistory();
  controls();
}

function giftInstructions() {
  const combined = state.tool === 'combined';
  const send = combined || state.tool === 'send';
  const sticker = send && $('sticker').checked;
  const auto = $('automatic').checked;
  $('gift-title').textContent = tools[state.tool].title;
  $('sticker-row').hidden = !send;
  $('sticker-info').textContent = auto ? 'Choose the largest readable stack in the first two rows.' : 'Pick the sticker on your phone before sending.';
  $('instructions').hidden = $('single-actions').hidden = auto;
  $('batch-hint').hidden = $('friend-count').hidden = !auto;
  $('start-batch').querySelector('span').textContent = combined ? 'Start gift run'
    : send ? 'Start sending gifts' : 'Start opening gifts';
  const plan = combined ? [
    'Open any incoming gift and wait for confirmation.',
    'Even if there’s no incoming gift, check whether this friend can receive one. If so, send the first available postcard' +
      (sticker ? ' with a sticker.' : ' without a sticker.'),
    'Log both results and swipe left. If opening hits its daily limit or gifts run out, keep doing the other action.',
  ] : [
    send ? 'Leave incoming gifts unopened. Skip friends whose Send Gift button is disabled.' : 'Check each friend for an incoming postcard.',
    send ? 'Choose the first available postcard' + (sticker ? ', attach an available sticker and send.' : ' and send it without a sticker.')
      : 'Open the gift and wait for the rewards. Log each friend and any skip reason in Run history.',
    send ? 'Log each friend, sticker and skip reason, then swipe left to the next friend.'
      : 'Swipe left to the next friend. Stop at the friend limit or the end of the list.',
  ];
  $('sequence').replaceChildren(...plan.map(step => el('li', step)));
  renderPanels();
  const steps = send ? [
    'Choose a friend on your phone and tap Send Gift.',
    'Select a postcard. Leave the Send button visible.',
    sticker ? 'Scan the card to open the sticker picker. Choose a sticker on your phone, then scan again.'
      : 'Scan and check the postcard before sending.',
  ] : [
    'Open your Friends list and select a gift.',
    'Leave the incoming postcard open with the Open button visible.',
    'Scan the postcard and confirm the gift here.',
  ];
  $('instructions').replaceChildren(...steps.map(step => el('li', step)));
  const note = send
    ? 'Each send shares the PokéStop location' + (sticker ? ' and uses one sticker.' : '.')
    : auto ? 'Postcards won’t be pinned. Every visit counts toward the limit.' : 'Pin the postcard on your phone first if you want to keep it.';
  $('gift-note').replaceChildren(icon('info'), el('span', (combined ? 'Incoming postcards won’t be pinned. ' : '') + note));
}

function giftModeChanged() {
  clearCard();
  if (state.job && !state.job.active) state.dismissed = state.job.id;
  giftInstructions();
  controls();
}
$('automatic').onchange = $('single').onchange = giftModeChanged;
$('start-batch').onclick = () => {
  if (!$('friends').reportValidity()) return;
  const combined = state.tool === 'combined';
  const send = combined || state.tool === 'send';
  const intent = {tool: state.tool, serial: state.serial, sticker: send && $('sticker').checked,
    limit: $('all-friends').checked ? null : $('friends').valueAsNumber};
  const scope = intent.limit ? 'Visit up to ' + intent.limit + (intent.limit === 1 ? ' friend' : ' friends')
    : 'Visit friends until the end of the list';
  const actions = [];
  if (!send || combined) actions.push('Open incoming gifts without pinning their postcards.');
  if (send) actions.push('Send the first available gift to each eligible friend' +
    (intent.sticker ? ' with one sticker from a visible stack.' : ' without stickers.') +
    ' This shares each postcard’s location.');
  if (combined) actions.push('If the name doesn’t match after opening, skip sending and move on.');
  const buttons = el('div', '', 'confirm-row');
  buttons.append(button('Cancel', () => $('dialog').close(), 'secondary'), button('Start batch', async () => {
    $('dialog').close();
    state.busy = true;
    controls();
    alertUser();
    try {
      showJob(await api('gift/batch', {...intent, confirm: true}));
    } catch (error) {
      alertUser(error.message);
    } finally {
      state.busy = false;
      controls();
    }
  }));
  showDialog(combined ? 'Open and send gifts?' : send ? 'Send gifts automatically?' : 'Open gifts automatically?',
    el('p', scope + ' on ' + $('model').textContent + ', starting with the current friend. Skipped and unverified visits count.'),
    el('p', actions.join(' ')), el('p', 'PokéKit will swipe to each next friend without asking again. Keep the phone untouched.'), buttons);
};

let expiry;
function clearCard(discard = true) {
  clearTimeout(expiry);
  if (state.review && discard) api('gift/discard', {token: state.review.token}).catch(() => {});
  state.review = null;
  if ($('enlarged')) {
    $('dialog').close();
    $('enlarged').remove();
  }
  $('approved').checked = false;
  $('review-check').hidden = $('postcard').hidden = $('clear').hidden = $('zoom').hidden = $('confirm-gift').hidden = true;
  $('postcard').removeAttribute('src');
  $('placeholder').hidden = false;
  $('scan').className = 'primary';
  $('scan').replaceChildren(icon('scan'), 'Scan postcard');
  $('gift-outcome').hidden = true;
}

function giftNote(text, warning = false) {
  $('gift-outcome').className = warning ? 'notice warning' : 'notice';
  $('gift-outcome').textContent = text;
  $('gift-outcome').hidden = false;
}

$('sticker').onchange = () => { clearCard(); giftInstructions(); };
$('approved').onchange = controls;
$('clear').onclick = () => clearCard();
$('postcard').onload = controls;
$('postcard').onerror = () => { clearCard(); giftNote('The preview could not be displayed. Scan again.', true); };
$('zoom').onclick = $('postcard').onclick = () => {
  const image = $('postcard').cloneNode();
  image.id = 'enlarged';
  showDialog('Postcard preview', image);
};
$('dialog').addEventListener('close', () => $('enlarged')?.remove());
$('scan').onclick = async () => {
  clearCard(false);
  const intent = {tool: state.tool, serial: state.serial, sticker: state.tool === 'send' && $('sticker').checked};
  state.busy = true;
  controls();
  $('scan').textContent = 'Scanning…';
  try {
    const {action, token, image} = await api('gift/scan', intent);
    state.review = {...intent, action, token};
    $('postcard').src = image;
    $('postcard').hidden = $('clear').hidden = $('zoom').hidden = $('confirm-gift').hidden = $('review-check').hidden = false;
    $('placeholder').hidden = true;
    const picker = action === 'add sticker';
    $('scan').className = 'secondary';
    $('scan').textContent = 'Rescan';
    $('confirm-gift').textContent = picker ? 'Choose sticker on phone' : action === 'open' ? 'Open gift'
      : intent.sticker ? 'Send with sticker' : 'Send gift';
    $('review-check').querySelector('span').textContent = picker ? 'I want to open the sticker picker for this gift.'
      : 'I’ve checked the friend and postcard on my phone' + (intent.sticker ? ', including the sticker.' : '.');
    giftNote(picker ? 'The sticker picker will open on your phone. The gift will stay unsent.'
      : 'Confirm the friend yourself. PokéKit checks the displayed card and can’t verify the account.');
    expiry = setTimeout(() => { clearCard(); giftNote('Preview expired. Scan the card again.'); }, 60000);
  } catch (error) {
    clearCard();
    giftNote(error.message, true);
  } finally {
    state.busy = false;
    controls();
  }
};

$('confirm-gift').onclick = async () => {
  if (!state.review || !$('approved').checked) return;
  const review = state.review;
  state.busy = true;
  clearCard(false);
  controls();
  giftNote('Checking a fresh screen…');
  try {
    const result = await api('gift/confirm', {...review, confirm: true});
    if (result.outcome === 'choose') {
      giftNote('Select a sticker on your phone, then scan the postcard again. Check that Change Sticker is visible.');
    } else if (result.outcome === 'verified') {
      giftNote(review.tool === 'send' ? 'Gift sent. The game showed a confirmation.' : 'Gift opened. The game showed a confirmation.');
    } else if (result.outcome === 'daily_limit' || result.outcome === 'out_of_gifts') {
      giftNote(limitMessage({limits: [review.tool], out_of_gifts: result.outcome === 'out_of_gifts'}));
    } else {
      giftNote('Could not verify the result. Check the game before doing anything else. No tap was repeated.', true);
    }
  } catch (error) {
    giftNote(error.message + ' Check the phone before continuing.', true);
  } finally {
    state.busy = false;
    controls();
    loadHistory();
  }
};

function historyPage() { return location.hash === '#history'; }
function title(run) {
  if (run.tool === 'rename') return run.preview ? 'IV preview' : 'IV Renamer';
  return tools[run.tool].title;
}
function unresolvedCount(run) {
  return (run.unverified || 0) + (run.status === 'active' ? 0 : run.pending);
}
function resultText(run) {
  if (run.batch) {
    const unresolved = unresolvedCount(run);
    const done = run.tool === 'combined' ? run.opened + ' opened · ' + run.sent + ' sent'
      : run.changed + (run.tool === 'send' ? ' sent' : ' opened');
    return done + ' · ' + run.skipped + ' skipped' +
      (unresolved ? ' · ' + unresolved + ' unverified' : '');
  }
  if (run.limits?.length) return limitMessage(run);
  if (run.tool === 'open') return 'Incoming gift';
  if (run.tool === 'send') {
    const attached = run.items[0]?.sticker_attached;
    return typeof attached === 'boolean' ? (attached ? 'With sticker' : 'Without sticker') : 'Outgoing gift';
  }
  return run.changed + (run.preview ? ' previewed' : ' renamed') + ' · ' + run.skipped + ' skipped';
}
const outcomes = {active: 'In progress', completed: 'Completed', stopped: 'Stopped', incomplete: 'Incomplete', unverified: 'Unverified'};
function details(run) {
  const nodes = [el('p', new Date(run.time).toLocaleString() + ' · ' + duration(run.duration))];
  if (run.status === 'active') {
    nodes.push(button('View live progress', () => {
      $('dialog').close();
      location.hash = '#tools';
    }, 'link'));
  } else if (run.stop_reason || run.pending) {
    const message = run.stop_reason || 'Check the phone before restarting.';
    const count = run.pending ? run.pending + (run.pending === 1 ? ' unverified action. ' : ' unverified actions. ') : '';
    nodes.push(el('div', count + message, 'notice warning'));
  }
  if (run.tool === 'rename' || run.batch) {
    const totals = el('div', '', 'counts');
    counts(totals, run.tool, run.preview, run, unresolvedCount(run));
    nodes.push(totals);
    if (run.limits?.length) nodes.push(el('div', limitMessage(run), 'notice'));
    if (run.batch && ['combined', 'send'].includes(run.tool)) {
      const stickers = run.sticker ? 'Stickers requested' : 'Stickers off';
      nodes.push(el('p', stickers + (run.tool === 'combined' ? '. A friend counts as skipped only if both actions were skipped.' : '')));
    }
  } else {
    nodes.push(el('p', resultText(run)));
  }
  if (run.tool !== 'rename' && run.count > run.items.length) {
    const all = button('Show all ' + run.count + ' visits', async () => {
      all.disabled = true;
      try {
        const full = await api('history/friends', {id: run.id});
        if (all.isConnected && $('dialog').open) details(full);
      } catch (error) {
        all.replaceWith(el('p', error.message));
      }
    }, 'link');
    nodes.push(all);
  }
  if (run.items.length) {
    const friends = run.count > run.items.length ? 'Latest ' + run.items.length + ' visits' : 'Friends visited';
    nodes.push(el('h3', run.tool !== 'rename' && run.batch ? friends : 'Latest actions'));
  }
  for (const item of run.items) {
    if (run.tool === 'combined') {
      nodes.push(combinedRow(item, run.status));
      continue;
    }
    if (run.tool !== 'rename') {
      nodes.push(friendRow(run.tool, {...item, friend: item.before, reason: item.after}));
      continue;
    }
    const row = el('div', '', 'item');
    row.append(el('span', item.before + (item.after ? ' → ' + item.after : '')),
      el('small', (item.ivs ? item.ivs.join('/') + ' · ' : '') + item.status));
    nodes.push(row);
  }
  showDialog(title(run) + ' · ' + outcomes[run.status], ...nodes);
}

function renderHistory() {
  const full = historyPage();
  const filter = full ? $('filter').value : 'all';
  const list = state.runs.filter(run => filter === 'all' || run.tool === filter);
  const rows = list.slice(0, full ? state.limit : 3).map(run => {
    const row = button('', () => details(run), 'run');
    const name = el('span', '', 'kind');
    const symbol = el('span', '', 'symbol ' + run.tool);
    symbol.append(icon(run.preview ? 'eye' : tools[run.tool].icon));
    name.append(symbol, title(run));
    const time = new Date(run.time).toLocaleString([], {month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit'});
    row.append(name, el('span', resultText(run), 'results'), el('time', time),
      el('span', outcomes[run.status], 'pill ' + run.status), icon('right'));
    return row;
  });
  $('run-list').replaceChildren(...(rows.length ? rows : [el('p', 'No runs yet.', 'empty')]));
  $('more').hidden = !full || list.length <= state.limit;
}
async function loadHistory() {
  try {
    state.runs = await api('history');
    renderHistory();
  } catch {
    $('run-list').replaceChildren(el('p', 'Could not load local run history.', 'empty'));
  }
}
$('filter').onchange = () => { state.limit = 20; renderHistory(); };
$('more').onclick = () => { state.limit += 20; renderHistory(); };
$('reload').onclick = loadHistory;

function navigate() {
  const full = historyPage();
  $('tools').hidden = full;
  $('all').hidden = full;
  $('filters').hidden = !full;
  $('history-title').textContent = full ? 'Run history' : 'Recent runs';
  $('nav-history').toggleAttribute('aria-current', full);
  $('nav-tools').toggleAttribute('aria-current', !full);
  $(full ? 'nav-history' : 'nav-tools').setAttribute('aria-current', 'page');
  document.title = 'PokéKit · ' + (full ? 'Run history' : 'Toolbox');
  if (full) clearCard();
  controls();
  window.scrollTo(0, 0);
  loadHistory();
}

async function poll() {
  try {
    const {job, stop} = await api('state');
    state.online = true;
    state.stop = stop;
    $('marker').hidden = !stop;
    if (stop && state.review) clearCard();
    if (job || state.job) showJob(job);
  } catch {
    state.online = false;
  } finally {
    $('offline').hidden = state.online;
    controls();
    setTimeout(poll, state.job?.active ? 850 : 3000);
  }
}

for (const node of document.querySelectorAll('[data-icon]')) node.append(icon(node.dataset.icon));
for (const tab of document.querySelectorAll('[data-tool]')) tab.onclick = () => chooseTool(tab.dataset.tool);
window.addEventListener('hashchange', navigate);
navigate();
refreshDevices();
setInterval(() => { if (!state.busy && !state.job?.active && !document.hidden) refreshDevices(); }, 12000);
poll();
api('examples').then(data => { state.examples = data; renderExample(); }).catch(() => { $('shuffle').disabled = true; });
