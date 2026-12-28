(() => {
  const root = document.documentElement;
  const themeToggle = document.querySelector('[data-theme-toggle]');
  const themeLabel = themeToggle?.querySelector('[data-theme-label]');
  const themeColor = document.querySelector('[data-theme-color]');
  const setTheme = (theme, persist = true) => {
    const isDark = theme !== 'light';
    root.dataset.theme = isDark ? 'dark' : 'light';
    root.style.colorScheme = isDark ? 'dark' : 'light';
    if (themeToggle) {
      themeToggle.setAttribute('aria-checked', String(isDark));
      themeToggle.setAttribute('aria-label', isDark ? 'Switch to light theme' : 'Switch to dark theme');
    }
    if (themeLabel) themeLabel.textContent = isDark ? 'Dark theme' : 'Light theme';
    if (themeColor) themeColor.content = isDark ? '#101113' : '#f7f7f5';
    if (persist) {
      try { localStorage.setItem('card-ledger-theme', isDark ? 'dark' : 'light'); } catch (_) {}
    }
  };
  setTheme(root.dataset.theme || 'dark', false);
  themeToggle?.addEventListener('click', () => setTheme(root.dataset.theme === 'dark' ? 'light' : 'dark'));

  const wallet = document.querySelector('#wallet-list');
  if (wallet) {
    const controls = document.querySelector('.wallet-controls');
    const [previous, next] = controls.querySelectorAll('button');
    const indexLabel = document.querySelector('.wallet-index');
    const sync = () => {
      const index = Math.round(wallet.scrollLeft / wallet.clientWidth);
      controls.hidden = wallet.children.length < 2;
      previous.disabled = index === 0;
      next.disabled = index >= wallet.children.length - 1;
      const label = controls.hidden ? '' : (index + 1) + ' / ' + wallet.children.length;
      if (indexLabel.textContent !== label) indexLabel.textContent = label;
    };
    [previous, next].forEach((button, index) => {
      button.addEventListener('click', () => {
        wallet.scrollBy({ left: wallet.clientWidth * (index ? 1 : -1) });
      });
    });
    wallet.addEventListener('scroll', sync, { passive: true });
    new ResizeObserver(sync).observe(wallet);
    sync();
  }

  const months = document.querySelectorAll('.bars button:not(:disabled)');
  months.forEach(button => button.addEventListener('click', () => {
    months.forEach(month => {
      month.setAttribute('aria-pressed', String(button === month));
      document.getElementById(month.getAttribute('aria-controls')).hidden = month !== button;
    });
  }));

  const navToggle = document.querySelector('[data-nav-toggle]');
  const nav = document.querySelector('#primary-nav');
  const navLabel = navToggle?.querySelector('[data-nav-label]');
  if (navToggle && nav) {
    navToggle.addEventListener('click', () => {
      const open = nav.classList.toggle('is-open');
      navToggle.setAttribute('aria-expanded', String(open));
      if (navLabel) navLabel.textContent = open ? 'Close navigation' : 'Open navigation';
    });
    document.addEventListener('click', (event) => {
      if (nav.classList.contains('is-open') && !nav.contains(event.target) && !navToggle.contains(event.target)) {
        nav.classList.remove('is-open');
        navToggle.setAttribute('aria-expanded', 'false');
        if (navLabel) navLabel.textContent = 'Open navigation';
      }
    });
  }

  document.querySelectorAll('[data-dismiss]').forEach((button) => {
    button.addEventListener('click', () => button.closest('.flash')?.remove());
  });

  document.querySelectorAll('[data-confirm]').forEach((button) => {
    button.addEventListener('click', (event) => {
      if (!window.confirm(button.dataset.confirm)) event.preventDefault();
    });
  });

  const imageInput = document.querySelector('input[name="image_filename"]');
  const imagePreview = document.querySelector('#card-preview-image');
  const imageFallback = document.querySelector('#card-preview-fallback');
  const nameInput = document.querySelector('input[name="name"]');
  const bankInput = document.querySelector('input[name="bank"]');
  const last4Input = document.querySelector('input[name="last4"]');
  const previewName = document.querySelector('#card-preview-name');
  const previewBank = document.querySelector('#card-preview-bank');
  const previewLast4 = document.querySelector('#card-preview-last4');
  const updateImagePreview = (filename) => {
    const value = filename.trim();
    if (imagePreview) {
      imagePreview.hidden = !value;
      if (value) imagePreview.src = `/images/${encodeURIComponent(value)}`;
    }
    if (imageFallback) imageFallback.hidden = Boolean(value);
  };
  if (imageInput) {
    updateImagePreview(imageInput.value || '');
    imageInput.addEventListener('input', () => updateImagePreview(imageInput.value || ''));
  }
  document.querySelectorAll('[data-image-choice]').forEach((choice) => {
    choice.addEventListener('change', () => {
      if (!choice.checked) return;
       const filename = choice.dataset.imageChoice || '';
       if (imageInput) imageInput.value = filename;
       updateImagePreview(filename);
    });
  });
  if (nameInput && previewName) nameInput.addEventListener('input', () => { previewName.textContent = nameInput.value || 'Your card'; });
  if (bankInput && previewBank) bankInput.addEventListener('input', () => { previewBank.textContent = bankInput.value || 'Issuer'; });
  if (last4Input && previewLast4) last4Input.addEventListener('input', () => { previewLast4.textContent = last4Input.value ? `•••• ${last4Input.value}` : '•••• ••••'; });

  const accountPicker = document.querySelector('[data-account-picker]');
  const newAccountField = document.querySelector('[data-new-account]');
  const updateAccountPicker = () => {
    if (!accountPicker || !newAccountField) return;
    const creating = accountPicker.value === 'new';
    newAccountField.hidden = !creating;
    const input = newAccountField.querySelector('input');
    if (input) { input.disabled = !creating; input.required = creating; }
  };
  accountPicker?.addEventListener('change', () => {
    updateAccountPicker();
    const balance = document.querySelector('input[name="balance"]');
    if (balance) balance.value = '';
  });
  updateAccountPicker();

  document.querySelectorAll('[data-account-select]').forEach((link) => {
    link.addEventListener('click', (event) => {
      if (!accountPicker) return;
      const option = Array.from(accountPicker.options).find((item) => item.dataset.accountName === link.dataset.accountSelect);
      if (!option) return;
      const balance = document.querySelector('input[name="balance"]');
      accountPicker.value = option.value;
      updateAccountPicker();
      // A previous account's unsaved balance must not be submitted to this one.
      if (balance) balance.value = '';
      event.preventDefault();
      history.replaceState(null, '', '#record-points');
      const form = document.querySelector('#record-points');
      if (form) form.scrollIntoView({ block: 'center', behavior: 'smooth' });
      if (balance) requestAnimationFrame(() => balance.focus({ preventScroll: true }));
    });
  });

  document.querySelectorAll('time.js-local-datetime').forEach((time) => {
    const value = time.getAttribute('datetime');
    const parsed = value ? new Date(value) : null;
    if (!parsed || Number.isNaN(parsed.getTime())) return;
    const parts = new Intl.DateTimeFormat('en-SG', { day: '2-digit', month: 'short', year: 'numeric', timeZone: root.dataset.timezone || 'Asia/Singapore' }).formatToParts(parsed);
    const day = parts.find((part) => part.type === 'day')?.value || '';
    const monthValue = parts.find((part) => part.type === 'month')?.value || '';
    const month = /^(?:Sep|Sept)$/.test(monthValue) ? 'Sept' : monthValue;
    const year = parts.find((part) => part.type === 'year')?.value || '';
    time.textContent = `${day} ${month} ${year}`;
    time.title = new Intl.DateTimeFormat('en-SG', { dateStyle: 'medium', timeStyle: 'short', timeZone: root.dataset.timezone || 'Asia/Singapore' }).format(parsed);
  });

  document.querySelectorAll('form[method="post"]').forEach((form) => {
    form.addEventListener('submit', (event) => {
      if (form.dataset.submitting) { event.preventDefault(); return; }
      form.dataset.submitting = 'true';
      form.setAttribute('aria-busy', 'true');
      requestAnimationFrame(() => form.querySelectorAll('button[type="submit"]').forEach((button) => {
        button.disabled = true;
        button.dataset.originalText = button.textContent;
        if (button === event.submitter) button.textContent = form.action.endsWith('/telegram/test') ? 'Sending…' : 'Saving…';
      }));
    });
  });
  window.addEventListener('pageshow', () => {
    document.querySelectorAll('form[data-submitting]').forEach((form) => {
      delete form.dataset.submitting;
      form.removeAttribute('aria-busy');
      form.querySelectorAll('button[data-original-text]').forEach((button) => {
        button.disabled = false; button.textContent = button.dataset.originalText; delete button.dataset.originalText;
      });
    });
  });

  const feePanel = document.querySelector('.fee-panel');
  const feeStatus = feePanel?.querySelector('.status-pill')?.textContent.trim().toLowerCase();
  const feeActions = feePanel?.querySelector('.fee-actions');
  if (feeActions && document.body.hasAttribute('data-archived-card')) feeActions.hidden = true;
  if (feeActions && (feeStatus === 'waived' || feeStatus === 'paid')) feeActions.hidden = true;
  feeActions?.querySelectorAll('button').forEach((button) => {
    if (button.textContent.trim().toLowerCase() === 'request waiver') button.textContent = 'Record waiver request';
  });
})();
