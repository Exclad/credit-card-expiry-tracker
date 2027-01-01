(() => {
  const root = document.documentElement;
  const all = (selector, from = document) => Array.from(from.querySelectorAll(selector));

  // Theme
  const themeToggle = document.querySelector('[data-theme-toggle]');
  const themeColor = document.querySelector('[data-theme-color]');
  const setTheme = (theme, persist = true) => {
    const isDark = theme !== 'light';
    root.dataset.theme = isDark ? 'dark' : 'light';
    themeToggle?.setAttribute('aria-checked', String(isDark));
    themeToggle?.setAttribute('aria-label', isDark ? 'Switch to light theme' : 'Switch to dark theme');
    if (themeColor) themeColor.content = isDark ? '#1a3042' : '#e1ecf1';
    if (persist) { try { localStorage.setItem('card-ledger-theme', root.dataset.theme); } catch (_) {} }
  };
  setTheme(root.dataset.theme || 'dark', false);
  themeToggle?.addEventListener('click', () => setTheme(root.dataset.theme === 'dark' ? 'light' : 'dark'));

  // Overview: choosing a stop shows it beside the line, or opens it in place on a phone.
  const stage = document.querySelector('.stage');
  const stops = all('[data-stop]');
  if (stage && stops.length) {
    const narrow = window.matchMedia('(max-width: 999px)');
    const panelFor = (stop) => document.getElementById(`panel-${stop.dataset.stop}`);
    const show = (chosen, scroll = false) => {
      stops.forEach((stop) => {
        const on = stop === chosen;
        const panel = panelFor(stop);
        stop.closest('.stop').classList.toggle('is-on', on);
        if (on) stop.setAttribute('aria-current', 'true'); else stop.removeAttribute('aria-current');
        if (!panel) return;
        const home = narrow.matches ? stop.nextElementSibling : stage;
        if (panel.parentElement !== home) home.append(panel);
        panel.hidden = !on;
      });
      if (!chosen) return;
      const top = chosen.getBoundingClientRect().top;
      if (scroll && narrow.matches && (top < 0 || top > window.innerHeight * .6)) chosen.scrollIntoView({ block: 'start', behavior: 'smooth' });
    };
    const current = () => stops.find((stop) => stop.hasAttribute('aria-current'));
    stops.forEach((stop) => stop.addEventListener('click', (event) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      const closing = narrow.matches && stop === current();
      show(closing ? null : stop, true);
      history.replaceState(null, '', closing ? '/' : `/?stop=${encodeURIComponent(stop.dataset.stop)}`);
    }));
    narrow.addEventListener('change', () => show(current() || stops[0]));
    show(current() || stops[0]);
  }

  // Follow-up questions open under the buttons, one at a time.
  all('[data-sheets]').forEach((group) => {
    const buttons = all('[data-sheet]', group);
    buttons.forEach((button) => button.addEventListener('click', () => {
      const opening = button.getAttribute('aria-expanded') !== 'true';
      buttons.forEach((other) => {
        const on = opening && other === button;
        other.setAttribute('aria-expanded', String(on));
        document.getElementById(other.dataset.sheet).classList.toggle('is-open', on);
      });
      if (opening) document.getElementById(button.dataset.sheet).querySelector('input:not([type="hidden"])')?.focus();
    }));
  });

  // Fees: each month on the year line lists its cards.
  const months = all('.months button:not(:disabled)');
  months.forEach((button) => button.addEventListener('click', () => months.forEach((month) => {
    month.setAttribute('aria-pressed', String(button === month));
    document.getElementById(month.getAttribute('aria-controls')).hidden = month !== button;
  })));

  all('[data-dismiss]').forEach((button) => button.addEventListener('click', () => button.closest('.notice')?.remove()));
  all('[data-confirm]').forEach((button) => button.addEventListener('click', (event) => {
    if (!window.confirm(button.dataset.confirm)) event.preventDefault();
  }));

  // Card form: the card and its stop on the line update as you type.
  const field = (name) => document.querySelector(`.card-form [name="${name}"]`);
  const set = (id, value) => { const target = document.getElementById(id); if (target) target.textContent = value; };
  const imageInput = field('image_filename');
  const preview = document.getElementById('card-preview-image');
  const fallback = document.getElementById('card-preview-fallback');
  const showImage = (source) => {
    if (preview) { preview.hidden = !source; if (source) preview.src = source; }
    if (fallback) fallback.hidden = Boolean(source);
  };
  const updateImage = (filename) => showImage(filename && `/images/${encodeURIComponent(filename)}`);
  const upload = field('picture');
  const uploadPicture = document.getElementById('upload-picture');
  let uploadSource = '';
  const readUpload = () => {
    const file = upload.files[0];
    if (uploadSource) URL.revokeObjectURL(uploadSource);
    const problem = !file ? '' : !['image/png', 'image/jpeg', 'image/webp'].includes(file.type) ? 'Choose a PNG, JPG or WebP picture.' : file.size > 5 * 1024 * 1024 ? 'Choose a picture under 5 MB.' : '';
    upload.setCustomValidity(problem);
    uploadSource = file && !problem ? URL.createObjectURL(file) : '';
    uploadPicture.hidden = !uploadSource;
    if (uploadSource) uploadPicture.src = uploadSource;
    // The attached picture wins when the form is saved, so nothing in the list looks chosen.
    all('[data-image-choice]').forEach((choice) => { choice.checked = !file && choice.dataset.imageChoice === imageInput.value; });
    if (uploadSource) showImage(uploadSource); else updateImage(imageInput.value);
    if (problem) upload.reportValidity();
  };
  upload?.addEventListener('change', readUpload);
  // Some browsers keep the chosen file when the page reloads.
  if (upload?.files.length) readUpload();
  all('[data-image-choice]').forEach((choice) => choice.addEventListener('change', () => {
    if (!choice.checked) return;
    imageInput.value = choice.dataset.imageChoice || '';
    upload.value = '';
    readUpload();
  }));
  const updateStop = () => {
    const fee = Number(field('annual_fee')?.value || 0);
    const typed = (field('fee_anchor_date')?.value || '').trim().replace(/Sept/i, 'Sep');
    const parsed = typed ? new Date(/^\d{4}-/.test(typed) ? `${typed}T00:00:00` : typed) : null;
    const known = parsed && !Number.isNaN(parsed.getTime());
    set('card-preview-day', known ? `${parsed.getDate()} ${parsed.toLocaleString('en-GB', { month: 'short' })}` : 'No date');
    set('card-preview-fee', fee ? `Fee, ${document.querySelector('.card-form').dataset.currency} ${fee.toLocaleString('en', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : 'No annual fee');
  };
  if (field('name')) {
    field('name').addEventListener('input', (event) => { set('card-preview-name', event.target.value || 'Your card'); set('card-preview-plate', event.target.value || 'Your card'); });
    field('bank').addEventListener('input', (event) => { set('card-preview-bank', event.target.value || 'Bank'); set('card-preview-plate-bank', event.target.value || 'Bank'); });
    field('last4').addEventListener('input', (event) => set('card-preview-last4', event.target.value));
    ['annual_fee', 'fee_anchor_date'].forEach((name) => field(name).addEventListener('input', updateStop));
    updateStop();
  }

  // Recording a balance
  const accountPicker = document.querySelector('[data-account-picker]');
  const newAccountField = document.querySelector('[data-new-account]');
  const balance = document.querySelector('#record-points input[name="balance"]');
  const updateAccountPicker = () => {
    if (!accountPicker || !newAccountField) return;
    const creating = accountPicker.value === 'new';
    newAccountField.hidden = !creating;
    const input = newAccountField.querySelector('input');
    input.disabled = !creating;
    input.required = creating;
  };
  accountPicker?.addEventListener('change', () => { updateAccountPicker(); if (balance) balance.value = ''; });
  updateAccountPicker();
  all('[data-account-select]').forEach((link) => link.addEventListener('click', (event) => {
    const option = accountPicker && Array.from(accountPicker.options).find((item) => item.dataset.accountName === link.dataset.accountSelect);
    if (!option) return;
    accountPicker.value = option.value;
    updateAccountPicker();
    // A previous account's unsaved balance must not be submitted to this one.
    if (balance) balance.value = '';
    event.preventDefault();
    history.replaceState(null, '', '#record-points');
    document.querySelector('#record-points')?.scrollIntoView({ block: 'center', behavior: 'smooth' });
    requestAnimationFrame(() => balance?.focus({ preventScroll: true }));
  }));

  // Times are stored with an offset and shown in the app's timezone.
  all('time.js-local-datetime').forEach((time) => {
    const parsed = new Date(time.getAttribute('datetime') || '');
    if (Number.isNaN(parsed.getTime())) return;
    const timeZone = root.dataset.timezone || 'Asia/Singapore';
    const parts = new Intl.DateTimeFormat('en-SG', { day: 'numeric', month: 'short', year: 'numeric', timeZone }).formatToParts(parsed);
    const part = (type) => parts.find((item) => item.type === type)?.value || '';
    time.textContent = `${part('day')} ${/^(?:Sep|Sept)$/.test(part('month')) ? 'Sept' : part('month')} ${part('year')}`;
    time.title = new Intl.DateTimeFormat('en-SG', { dateStyle: 'medium', timeStyle: 'short', timeZone }).format(parsed);
  });

  // Each form submits once. Going back in the browser makes it usable again.
  all('form[method="post"]').forEach((form) => form.addEventListener('submit', (event) => {
    if (form.dataset.submitting) { event.preventDefault(); return; }
    form.dataset.submitting = 'true';
    form.setAttribute('aria-busy', 'true');
    requestAnimationFrame(() => all('button[type="submit"]', form).forEach((button) => {
      button.disabled = true;
      button.dataset.originalText = button.textContent;
      if (button === event.submitter) button.textContent = form.action.endsWith('/telegram/test') ? 'Sending…' : 'Saving…';
    }));
  }));
  window.addEventListener('pageshow', () => all('form[data-submitting]').forEach((form) => {
    delete form.dataset.submitting;
    form.removeAttribute('aria-busy');
    all('button[data-original-text]', form).forEach((button) => {
      button.disabled = false; button.textContent = button.dataset.originalText; delete button.dataset.originalText;
    });
  }));
})();
