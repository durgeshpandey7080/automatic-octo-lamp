// Integer arithmetic mirrors the server's Decimal calculations, including half-up rounding.
(() => {
  const form = document.getElementById('reading-form');
  if (!form) return;
  const rows = Array.from(form.querySelectorAll('tr[data-fuel]'));
  const banner = document.getElementById('draft-alert-banner');
  
  const parse = (text) => {
    if (!text || !/^\d+(\.\d{0,3})?$/.test(text.trim())) return null;
    const [whole, fraction = ''] = text.trim().split('.');
    return BigInt(whole) * 1000n + BigInt(fraction.padEnd(3, '0'));
  };
  const format = (value, places) => {
    const isNegative = value < 0n;
    const absVal = isNegative ? -value : value;
    const str = absVal.toString().padStart(places + 1, '0');
    const result = str.slice(0, -places) + '.' + str.slice(-places);
    return isNegative ? '-' + result : result;
  };

  const update = () => {
    let total = 0n, complete = true;
    for (const row of rows) {
      const openingInput = row.querySelector('[name$="-opening_litres"]');
      const closingInput = row.querySelector('[name$="-closing_litres"]');
      const rolloverCheck = row.querySelector('[name$="-is_rollover"]');
      const opening = parse(openingInput?.value || '');
      const closing = parse(closingInput?.value || '');
      const isRollover = rolloverCheck?.checked;
      const capacity = parse(row.querySelector('[name$="-meter_max_capacity"]')?.value || '');
      const testing = parse(row.querySelector('[name$="-testing_litres"]')?.value || '') || 0n;

      // Inline validation: Closing < Opening without rollover
      if (closingInput && opening !== null && closing !== null) {
        if (closing < opening && !isRollover) {
          closingInput.classList.add('reading-warning');
          closingInput.title = 'Closing reading cannot be less than opening reading unless rollover is checked.';
        } else {
          closingInput.classList.remove('reading-warning');
          closingInput.removeAttribute('title');
        }
      }

      let litres = null;
      if (opening !== null && closing !== null) {
        if (isRollover && capacity !== null && capacity >= opening) {
          litres = (capacity - opening) + closing - testing;
        } else if (closing >= opening) {
          litres = closing - opening - testing;
        }
      }

      const priceInput = form.querySelector('[name="' + row.dataset.fuel.toLowerCase() + '_price"]');
      const price = priceInput ? parse(priceInput.value) : null;
      const amount = (litres !== null && litres >= 0n && price !== null && price > 0n)
        ? (litres * price + 5000n) / 10000n
        : null;

      const litresPreview = row.querySelector('.litres-preview');
      if (litresPreview) {
        litresPreview.textContent = (litres === null || litres < 0n) ? '—' : format(litres, 3);
      }
      const duePreview = row.querySelector('.due-preview');
      if (duePreview) {
        duePreview.textContent = amount === null ? '—' : format(amount, 2);
      }

      if (amount === null) complete = false;
      else total += amount;
    }
    const previewTotal = document.getElementById('preview-total');
    if (previewTotal) {
      previewTotal.textContent = complete && rows.length === 8 ? format(total, 2) : '—';
    }
  };

  // Keyboard & numpad navigation for faster data entry
  form.addEventListener('keydown', (e) => {
    if (e.target.tagName !== 'INPUT' && e.target.tagName !== 'SELECT') return;
    const table = form.querySelector('.entry-table');
    if (!table || !table.contains(e.target)) return;

    if (e.key === 'Enter') {
      e.preventDefault();
      const inputs = Array.from(table.querySelectorAll('input:not([type=hidden]):not([type=checkbox]), select'));
      const idx = inputs.indexOf(e.target);
      if (idx !== -1 && idx + 1 < inputs.length) {
        inputs[idx + 1].focus();
        if (inputs[idx + 1].select) inputs[idx + 1].select();
      }
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      const currentTd = e.target.closest('td');
      const currentTr = e.target.closest('tr');
      if (!currentTd || !currentTr) return;
      const colIndex = Array.from(currentTr.children).indexOf(currentTd);
      const targetTr = e.key === 'ArrowDown' ? currentTr.nextElementSibling : currentTr.previousElementSibling;
      if (targetTr && targetTr.children[colIndex]) {
        const targetInput = targetTr.children[colIndex].querySelector('input, select');
        if (targetInput) {
          e.preventDefault();
          targetInput.focus();
          if (targetInput.select) targetInput.select();
        }
      }
    }
  });

  // Mobile Browser Optimization: Enable numeric keypad on touch devices
  form.querySelectorAll('input[type="number"], input[name$="_litres"], input[name$="_rupees"], input[name$="_price"], input[name$="_capacity"]').forEach((input) => {
    input.setAttribute('inputmode', 'decimal');
    input.setAttribute('autocomplete', 'off');
    input.setAttribute('autocorrect', 'off');
  });

  // Local Storage Draft Autosave & Recovery
  const dateVal = form.querySelector('[name$="date"]')?.value || 'today';
  const shiftVal = form.querySelector('[name$="number"]')?.value || '1';
  const draftKey = `pandey_pump_draft_${dateVal}_shift_${shiftVal}`;

  let saveTimeout;
  const saveDraft = () => {
    clearTimeout(saveTimeout);
    saveTimeout = setTimeout(() => {
      const draftData = {};
      const inputs = form.querySelectorAll('input:not([type=hidden]):not([name=csrfmiddlewaretoken]), select');
      inputs.forEach(inp => {
        if (inp.type === 'checkbox') draftData[inp.name] = inp.checked;
        else if (inp.value) draftData[inp.name] = inp.value;
      });
      if (Object.keys(draftData).length > 2) {
        localStorage.setItem(draftKey, JSON.stringify({
          time: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
          data: draftData
        }));
      }
    }, 400);
  };

  const checkDraft = () => {
    if (!banner) return;
    try {
      const saved = localStorage.getItem(draftKey);
      if (!saved) return;
      const parsed = JSON.parse(saved);
      if (!parsed || !parsed.data) return;

      banner.innerHTML = `
        <div class="hud-specular-card" style="display:flex;justify-content:space-between;align-items:center;padding:12px 16px;border-left:4px solid var(--hud-gold);background:rgba(245,194,107,0.08);border-radius:8px;gap:12px;flex-wrap:wrap;">
          <div style="display:flex;align-items:center;gap:10px;">
            <i data-lucide="history" style="width:18px;height:18px;color:var(--hud-gold);"></i>
            <span style="font-size:13px;font-weight:600;color:var(--text-heading)">
              Unsaved draft readings recovered from <strong>${parsed.time}</strong>.
            </span>
          </div>
          <div style="display:flex;gap:8px;">
            <button type="button" id="btn-restore-draft" class="button button-primary" style="padding:4px 14px;font-size:12px;">Restore Draft</button>
            <button type="button" id="btn-discard-draft" class="button button-secondary" style="padding:4px 14px;font-size:12px;">Dismiss</button>
          </div>
        </div>
      `;
      banner.style.display = 'block';
      if (window.lucide) window.lucide.createIcons({ root: banner });

      document.getElementById('btn-restore-draft')?.addEventListener('click', () => {
        for (const [name, val] of Object.entries(parsed.data)) {
          const el = form.querySelector(`[name="${name}"]`);
          if (el) {
            if (el.type === 'checkbox') el.checked = !!val;
            else el.value = val;
          }
        }
        update();
        banner.style.display = 'none';
      });

      document.getElementById('btn-discard-draft')?.addEventListener('click', () => {
        localStorage.removeItem(draftKey);
        banner.style.display = 'none';
      });
    } catch (e) {
      // Ignore draft read errors
    }
  };

  form.addEventListener('submit', () => {
    localStorage.removeItem(draftKey);
  });

  form.addEventListener('input', () => {
    update();
    saveDraft();
  });
  form.addEventListener('change', () => {
    update();
    saveDraft();
  });

  update();
  checkDraft();
})();
