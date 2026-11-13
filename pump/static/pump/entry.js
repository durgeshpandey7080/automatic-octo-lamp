// Integer arithmetic mirrors the server's Decimal calculations, including half-up rounding.
(() => {
  const form = document.getElementById('reading-form');
  if (!form) return;
  const rows = Array.from(form.querySelectorAll('tr[data-fuel]'));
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
      const opening = parse(row.querySelector('[name$="-opening_litres"]')?.value || '');
      const closing = parse(row.querySelector('[name$="-closing_litres"]')?.value || '');
      const isRollover = row.querySelector('[name$="-is_rollover"]')?.checked;
      const capacity = parse(row.querySelector('[name$="-meter_max_capacity"]')?.value || '');
      const testing = parse(row.querySelector('[name$="-testing_litres"]')?.value || '') || 0n;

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

  form.addEventListener('input', update);
  form.addEventListener('change', update);
  update();
})();
