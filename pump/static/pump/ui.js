(() => {
  // Navigation active state tracker
  const active = () => {
    document.querySelectorAll('.nav-link[data-section]').forEach(a => {
      const url = new URL(a.href, location.origin);
      a.classList.toggle('active', url.pathname === location.pathname && (location.hash || '#overview') === url.hash);
    });
    document.querySelectorAll('.nav-link').forEach(a => {
      if (a.classList.contains('active')) a.setAttribute('aria-current', 'page');
      else a.removeAttribute('aria-current');
    });
  };
  active();
  window.addEventListener('hashchange', active);

  // Web Access Modal Dialog Helpers
  window.openWebAccessModal = function() {
    const modal = document.getElementById('web-access-modal');
    if (modal) {
      if (typeof modal.showModal === 'function') {
        modal.showModal();
      } else {
        modal.setAttribute('open', '');
      }
    }
  };

  window.closeWebAccessModal = function() {
    const modal = document.getElementById('web-access-modal');
    if (modal) {
      if (typeof modal.close === 'function') {
        modal.close();
      } else {
        modal.removeAttribute('open');
      }
    }
  };

  window.copyText = function(text, btn) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(() => {
        const orig = btn.innerText;
        btn.innerText = '✓ Copied!';
        btn.style.background = '#dcfce7';
        setTimeout(() => { btn.innerText = orig; btn.style.background = ''; }, 2000);
      });
    } else {
      prompt('Copy URL:', text);
    }
  };
})();
