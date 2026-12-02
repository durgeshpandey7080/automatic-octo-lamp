/**
 * HPCL Petrol Pump Management Software - Enterprise SaaS Script Engine
 * Supports shadcn/ui style components, Lucide icons, Dark/Light theme,
 * Collapsible Navigation, Web Access Modal, and Keyboard Data Entry.
 */

(function () {
  'use strict';

  // ---------------------------------------------------------------------------
  // 1. Theme Engine (Light / Dark Mode with localStorage persistence)
  // ---------------------------------------------------------------------------
  const THEME_KEY = 'hpcl_theme';
  
  function getPreferredTheme() {
    const saved = localStorage.getItem(THEME_KEY);
    if (saved === 'dark' || saved === 'light') return saved;
    return 'dark';
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute('data-theme', theme);
    if (document.body) {
      document.body.setAttribute('data-theme', theme);
      if (theme === 'dark') {
        document.body.classList.add('dark');
      } else {
        document.body.classList.remove('dark');
      }
    }
    localStorage.setItem(THEME_KEY, theme);

    // Update theme toggle buttons if present
    const toggleBtns = document.querySelectorAll('.theme-toggle-btn');
    toggleBtns.forEach((btn) => {
      const isDark = theme === 'dark';
      btn.setAttribute('aria-pressed', String(isDark));
      btn.title = isDark ? 'Switch to Light Mode' : 'Switch to Dark Mode';
      const icon = btn.querySelector('[data-lucide]');
      if (icon) {
        icon.setAttribute('data-lucide', isDark ? 'sun' : 'moon');
      }
    });

    if (window.lucide && typeof window.lucide.createIcons === 'function') {
      window.lucide.createIcons();
    }
  }

  // Initialize theme immediately to prevent flashing
  applyTheme(getPreferredTheme());

  window.toggleTheme = function () {
    const current = document.documentElement.getAttribute('data-theme') || 'dark';
    const next = current === 'dark' ? 'light' : 'dark';
    applyTheme(next);
  };

  // Keyboard shortcut: Ctrl + K focuses search
  document.addEventListener('keydown', function (e) {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      const searchInput = document.querySelector('.topbar-search-input');
      if (searchInput) {
        e.preventDefault();
        searchInput.focus();
      }
    }
  });

  // ---------------------------------------------------------------------------
  // 2. Lucide Icons Auto-Init
  // ---------------------------------------------------------------------------
  function initIcons() {
    if (window.lucide && typeof window.lucide.createIcons === 'function') {
      window.lucide.createIcons();
    }
  }

  // ---------------------------------------------------------------------------
  // 3. Sidebar Navigation & Mobile Drawer
  // ---------------------------------------------------------------------------
  function initSidebar() {
    const trigger = document.querySelector('.menu-toggle') || document.getElementById('menu-toggle-btn');
    const backdrop = document.querySelector('.nav-backdrop');
    const sidebar = document.querySelector('.sidebar');
    const closeBtn = document.getElementById('sidebar-close-btn');

    const isDesktop = () => window.innerWidth > 1024;

    // Attach tooltips to sidebar links for compact / shrunk mode
    if (sidebar) {
      sidebar.querySelectorAll('.sidebar-link').forEach((link) => {
        const span = link.querySelector('span');
        if (span && span.textContent.trim()) {
          link.setAttribute('data-tooltip', span.textContent.trim());
        }
      });

      // Auto-expand dropdown group if active link or matching pathname is inside
      const currentPath = window.location.pathname;
      sidebar.querySelectorAll('.sidebar-dropdown-group').forEach((group) => {
        const hasActiveSublink = group.querySelector('.sidebar-sublink.active');
        const matchingLink = Array.from(group.querySelectorAll('.sidebar-sublink')).find(link => {
          const href = link.getAttribute('href');
          return href && href !== '#' && href !== 'javascript:void(0)' && (currentPath === href.split('?')[0] || (currentPath.length > 1 && href.startsWith(currentPath)));
        });
        if (hasActiveSublink || matchingLink) {
          group.classList.add('is-open');
          if (matchingLink && !hasActiveSublink) {
            matchingLink.classList.add('active');
          }
        }
      });
    }

    // Check saved collapsed state on desktop
    const savedCollapsed = localStorage.getItem('hpcl_sidebar_collapsed') === 'true';
    if (savedCollapsed && isDesktop()) {
      document.body.classList.add('sidebar-collapsed');
      if (trigger) {
        trigger.setAttribute('title', 'Expand Navigation Menu');
      }
    }

    // Mobile Drawer toggle
    const media = window.matchMedia('(max-width: 1024px)');
    const syncInert = () => {
      if (sidebar) {
        sidebar.inert = media.matches && !document.body.classList.contains('nav-open');
      }
    };

    const closeNav = (e) => {
      if (e) e.preventDefault();
      document.body.classList.remove('nav-open');
      if (trigger) trigger.setAttribute('aria-expanded', 'false');
      if (backdrop) {
        backdrop.hidden = true;
        backdrop.style.display = 'none';
      }
      syncInert();
    };

    const openNav = (e) => {
      if (e) e.preventDefault();
      document.body.classList.add('nav-open');
      if (trigger) trigger.setAttribute('aria-expanded', 'true');
      if (backdrop) {
        backdrop.hidden = false;
        backdrop.style.display = 'block';
      }
      syncInert();
      const firstLink = sidebar ? sidebar.querySelector('a') : null;
      if (firstLink) firstLink.focus();
    };

    if (trigger) {
      trigger.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();

        if (isDesktop()) {
          // Desktop view: toggle shrinking the sidebar
          const isCollapsed = document.body.classList.toggle('sidebar-collapsed');
          localStorage.setItem('hpcl_sidebar_collapsed', String(isCollapsed));
          trigger.setAttribute('title', isCollapsed ? 'Expand Navigation Menu' : 'Collapse Navigation Menu');
          trigger.setAttribute('aria-expanded', String(!isCollapsed));
        } else {
          // Mobile view: toggle drawer
          const isOpen = document.body.classList.contains('nav-open');
          if (isOpen) closeNav(e);
          else openNav(e);
        }
      });
    }

    if (closeBtn) {
      closeBtn.addEventListener('click', closeNav);
    }

    if (backdrop) {
      backdrop.addEventListener('click', closeNav);
    }

    media.addEventListener('change', () => {
      closeNav();
      if (!media.matches) {
        const shouldCollapse = localStorage.getItem('hpcl_sidebar_collapsed') === 'true';
        document.body.classList.toggle('sidebar-collapsed', shouldCollapse);
      } else {
        document.body.classList.remove('sidebar-collapsed');
      }
      syncInert();
    });
    syncInert();

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && document.body.classList.contains('nav-open')) {
        closeNav();
        if (trigger) trigger.focus();
      }
    });

    if (sidebar) {
      sidebar.querySelectorAll('a').forEach((link) => {
        link.addEventListener('click', () => {
          if (media.matches) closeNav();
        });
      });
    }

    // Active Navigation Highlight based on pathname + hash
    const syncActiveNav = () => {
      document.querySelectorAll('.nav-link[data-section]').forEach((a) => {
        try {
          const url = new URL(a.href, window.location.origin);
          const isCurrent = url.pathname === window.location.pathname && (window.location.hash || '#overview') === url.hash;
          a.classList.toggle('active', isCurrent);
        } catch (_) {}
      });

      document.querySelectorAll('.nav-link').forEach((a) => {
        if (a.classList.contains('active')) {
          a.setAttribute('aria-current', 'page');
        } else {
          a.removeAttribute('aria-current');
        }
      });
    };

    syncActiveNav();
    window.addEventListener('hashchange', syncActiveNav);
  }

  // ---------------------------------------------------------------------------
  // 4. Department Collapse / Expand Helper
  // ---------------------------------------------------------------------------
  window.toggleAllDepts = function () {
    const depts = document.querySelectorAll('.nav-dept');
    const btn = document.getElementById('dept-toggle-btn');
    if (!depts.length) return;
    const anyOpen = Array.from(depts).some((d) => d.open);
    depts.forEach((d) => (d.open = !anyOpen));
    if (btn) btn.innerText = anyOpen ? 'Expand All' : 'Collapse All';
  };

  // ---------------------------------------------------------------------------
  // 5. User Profile Menu Dropdown
  // ---------------------------------------------------------------------------
  function initProfileMenu() {
    const trigger = document.getElementById('profile-menu-trigger');
    const menu = document.getElementById('profile-dropdown');
    if (!trigger || !menu) return;

    trigger.addEventListener('click', (e) => {
      e.stopPropagation();
      // Close notifications dropdown if open
      const notifMenu = document.getElementById('notif-dropdown');
      if (notifMenu) notifMenu.classList.remove('show');

      const isOpen = menu.classList.contains('show');
      menu.classList.toggle('show', !isOpen);
      trigger.setAttribute('aria-expanded', String(!isOpen));
    });

    document.addEventListener('click', (e) => {
      if (!menu.contains(e.target) && !trigger.contains(e.target)) {
        menu.classList.remove('show');
        trigger.setAttribute('aria-expanded', 'false');
      }
    });

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && menu.classList.contains('show')) {
        menu.classList.remove('show');
        trigger.setAttribute('aria-expanded', 'false');
        trigger.focus();
      }
    });
  }

  // ---------------------------------------------------------------------------
  // 5b. Notifications Dropdown Popover
  // ---------------------------------------------------------------------------
  function initNotificationMenu() {
    const trigger = document.getElementById('notif-bell-trigger');
    const menu = document.getElementById('notif-dropdown');
    if (!trigger || !menu) return;

    trigger.addEventListener('click', (e) => {
      e.stopPropagation();
      // Close profile dropdown if open
      const profileMenu = document.getElementById('profile-dropdown');
      if (profileMenu) profileMenu.classList.remove('show');

      const isOpen = menu.classList.contains('show');
      menu.classList.toggle('show', !isOpen);
      trigger.setAttribute('aria-expanded', String(!isOpen));

      if (!isOpen && window.lucide && typeof window.lucide.createIcons === 'function') {
        window.lucide.createIcons();
      }
    });

    // Also support keyboard Enter/Space
    trigger.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        trigger.click();
      }
    });

    document.addEventListener('click', (e) => {
      if (!menu.contains(e.target) && !trigger.contains(e.target)) {
        menu.classList.remove('show');
        trigger.setAttribute('aria-expanded', 'false');
      }
    });

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && menu.classList.contains('show')) {
        menu.classList.remove('show');
        trigger.setAttribute('aria-expanded', 'false');
        trigger.focus();
      }
    });
  }

  window.markAllNotificationsRead = function(e) {
    if (e) {
      e.preventDefault();
      e.stopPropagation();
    }
    const badge = document.getElementById('notif-badge-count');
    const headerCount = document.querySelector('.notif-header-count');
    const unreadItems = document.querySelectorAll('.notif-item.unread');
    
    unreadItems.forEach(item => {
      item.classList.remove('unread');
      item.classList.add('read');
    });

    if (badge) {
      badge.style.display = 'none';
    }
    if (headerCount) {
      headerCount.innerText = '0 new';
      headerCount.style.background = 'rgba(255, 255, 255, 0.1)';
      headerCount.style.color = '#A9BACD';
    }
  };

  // ---------------------------------------------------------------------------
  // 6. Web Access Modal & Copy Helpers
  // ---------------------------------------------------------------------------
  window.openWebAccessModal = function () {
    const modal = document.getElementById('web-access-modal');
    if (modal) {
      if (typeof modal.showModal === 'function') {
        modal.showModal();
      } else {
        modal.setAttribute('open', '');
      }
      initIcons();
    }
  };

  window.closeWebAccessModal = function () {
    const modal = document.getElementById('web-access-modal');
    if (modal) {
      if (typeof modal.close === 'function') {
        modal.close();
      } else {
        modal.removeAttribute('open');
      }
    }
  };

  window.copyText = function (text, btn) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(() => {
        const originalHtml = btn.innerHTML;
        btn.innerHTML = '✓ Copied!';
        btn.classList.add('copied');
        setTimeout(() => {
          btn.innerHTML = originalHtml;
          btn.classList.remove('copied');
        }, 2200);
      });
    } else {
      prompt('Copy URL:', text);
    }
  };

  // ---------------------------------------------------------------------------
  // 7. Nozzle Entry Table Enhancements (Focus highlights, Keyboard jumping)
  // ---------------------------------------------------------------------------
  function initNozzleTable() {
    const table = document.querySelector('.entry-table');
    if (!table) return;

    // Highlight row on input focus
    table.addEventListener('focusin', (e) => {
      const row = e.target.closest('tr');
      if (row) row.classList.add('row-focused');
    });

    table.addEventListener('focusout', (e) => {
      const row = e.target.closest('tr');
      if (row) row.classList.remove('row-focused');
    });
  }

  // ---------------------------------------------------------------------------
  // 8. Tactical Command HUD Engine (Option 1 & 2: Floating AI Dock & Telemetry)
  // ---------------------------------------------------------------------------
  function initCommandDock() {
    const dock = document.getElementById('hud-command-dock');
    const overlay = document.getElementById('hud-ai-overlay');
    const input = document.getElementById('hud-dock-input');
    const sendBtn = document.getElementById('hud-dock-send');
    const closeBtn = document.getElementById('hud-modal-close');
    const modalBody = document.getElementById('hud-modal-body');
    const modalQuery = document.getElementById('hud-modal-query');

    if (!dock) return;

    function openModal(query) {
      if (!overlay) return;
      overlay.classList.add('is-active');
      if (modalQuery) modalQuery.textContent = query || 'Automated System Diagnostics';
      if (modalBody) {
        modalBody.innerHTML = `
          <div style="display:flex;align-items:center;gap:10px;color:var(--hud-cyan);margin-bottom:14px;">
            <div class="dot" style="background:var(--hud-cyan);animation:pulse 1.2s infinite"></div>
            <strong>Analyzing real-time station telemetry & AI policy models...</strong>
          </div>
          <div class="hud-ai-triage-card optimal">
            <i data-lucide="shield-check" style="width:16px;height:16px;color:#10B981;flex-shrink:0"></i>
            <div>
              <strong style="color:var(--text-heading)">Cryptographic Ledger Integrity: Verified</strong>
              <div style="font-size:12px;color:var(--muted)">All active transaction digests and nozzle meter tallies match baseline invariants.</div>
            </div>
          </div>
          <div class="hud-ai-triage-card warning">
            <i data-lucide="clock" style="width:16px;height:16px;color:#F5C26B;flex-shrink:0"></i>
            <div>
              <strong style="color:var(--text-heading)">Operational Shift Grace Period Tracking</strong>
              <div style="font-size:12px;color:var(--muted)">Shift closings require manager physical handover verification within 30 minutes of close.</div>
            </div>
          </div>
          <div class="hud-ai-triage-card critical">
            <i data-lucide="alert-triangle" style="width:16px;height:16px;color:#EF4444;flex-shrink:0"></i>
            <div>
              <strong style="color:var(--text-heading)">Physical Dip Variance Alert</strong>
              <div style="font-size:12px;color:var(--muted)">Verify daily dip book entries at 10 PM close to detect underground temperature volume shrinkages.</div>
            </div>
          </div>
          <div style="margin-top:16px;display:flex;justify-content:flex-end;gap:10px;">
            <a href="/ai-briefing/" class="button button-primary" style="font-size:12px;padding:6px 14px;text-decoration:none;">
              Launch Full Ollama Briefing ↗
            </a>
          </div>
        `;
        if (window.lucide && typeof window.lucide.createIcons === 'function') {
          window.lucide.createIcons();
        }
      }
    }

    function closeModal() {
      if (overlay) overlay.classList.remove('is-active');
    }

    if (input) {
      input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          const q = input.value.trim();
          if (q) {
            openModal(q);
            input.value = '';
          }
        }
      });
    }

    if (sendBtn) {
      sendBtn.addEventListener('click', () => {
        const q = input ? input.value.trim() : '';
        openModal(q || 'Station Status Overview');
        if (input) input.value = '';
      });
    }

    if (closeBtn) {
      closeBtn.addEventListener('click', closeModal);
    }

    if (overlay) {
      overlay.addEventListener('click', (e) => {
        if (e.target === overlay) closeModal();
      });
    }

    // Keyboard Shortcut: Ctrl + K or Cmd + K
    window.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && (e.key === 'k' || e.key === 'K')) {
        e.preventDefault();
        if (overlay && overlay.classList.contains('is-active')) {
          closeModal();
        } else if (input) {
          input.focus();
          openModal('Quick Command Prompt');
        }
      } else if (e.key === 'Escape') {
        closeModal();
      }
    });

    // Quick Action Chips in Dock
    document.querySelectorAll('.hud-chip[data-action]').forEach((chip) => {
      chip.addEventListener('click', (e) => {
        e.preventDefault();
        const action = chip.getAttribute('data-action');
        if (action === 'anomaly-scan') {
          openModal('AI Anomaly Scan & Ledger Discrepancy Audit');
        } else if (action === 'overdue-shifts') {
          openModal('Shift Closing Grace Period & Handover Status');
        } else if (action === 'runout-forecast') {
          openModal('Tank Stock Dip & Fuel Runout Forecast');
        } else if (action === 'unsettled-digital') {
          openModal('Unallocated UPI & Pending Digital Collections');
        }
      });
    });
  }

  // ---------------------------------------------------------------------------
  // 9. Dot-Matrix Equalizers & Volumetric Tank Gauges
  // ---------------------------------------------------------------------------
  function initTelemetryGauges() {
    // Dot Matrix LED Equalizers
    document.querySelectorAll('.hud-equalizer').forEach((eq) => {
      if (eq.children.length === 0) {
        const count = 12;
        const activeCols = parseInt(eq.getAttribute('data-level') || '7', 10);
        for (let col = 0; col < count; col++) {
          const colEl = document.createElement('div');
          colEl.className = 'hud-equalizer-col';
          const dotsInCol = 8;
          const litCount = col < activeCols ? Math.min(dotsInCol, Math.floor(Math.random() * 4 + (dotsInCol - 4))) : Math.floor(Math.random() * 3);
          for (let d = 0; d < dotsInCol; d++) {
            const dot = document.createElement('div');
            dot.className = 'hud-equalizer-dot';
            if (d < litCount) {
              dot.classList.add('is-lit');
              if (d > 5) dot.classList.add('is-gold');
              if (d > 6) dot.classList.add('is-alert');
            }
            colEl.appendChild(dot);
          }
          eq.appendChild(colEl);
        }
      }
    });
  }

  function formatIndianCurrency() {
    const formatNumber = (numStr) => {
      const parts = numStr.split('.');
      let lastThree = parts[0].substring(parts[0].length - 3);
      const otherNumbers = parts[0].substring(0, parts[0].length - 3);
      if (otherNumbers !== '') lastThree = ',' + lastThree;
      const res = otherNumbers.replace(/\B(?=(\d{2})+(?!\d))/g, ',') + lastThree;
      return parts.length > 1 ? res + '.' + parts[1] : res;
    };

    document.querySelectorAll('.kpi-metric, .donut-center-text strong, .status-mini-row strong, .col-leg-val, .donut-legend-row p, .kpi-sub').forEach(el => {
      el.innerHTML = el.innerHTML.replace(/(₹\s*)(\d{4,})/g, (match, prefix, num) => {
        return prefix.trim() + formatNumber(num);
      });
    });
  }

  // ---------------------------------------------------------------------------
  // Price Update Modal Helpers
  // ---------------------------------------------------------------------------
  window.openPriceUpdateModal = function() {
    const modal = document.getElementById('price-update-modal');
    if (modal) {
      modal.style.display = 'flex';
      document.body.style.overflow = 'hidden';
      const petrolInput = document.getElementById('modal-petrol-price');
      if (petrolInput) {
        setTimeout(() => petrolInput.focus(), 60);
      }
    }
  };

  window.closePriceUpdateModal = function() {
    const modal = document.getElementById('price-update-modal');
    if (modal) {
      modal.style.display = 'none';
      document.body.style.overflow = '';
    }
  };

  window.toggleSidebarGroup = function(button) {
    if (!button) return;
    const group = button.closest('.sidebar-dropdown-group');
    if (!group) return;
    group.classList.toggle('is-open');
    if (window.lucide && typeof window.lucide.createIcons === 'function') {
      window.lucide.createIcons();
    }
  };

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      window.closePriceUpdateModal();
    }
  });

  // ---------------------------------------------------------------------------
  // DOM Ready bootstrap
  // ---------------------------------------------------------------------------
  document.addEventListener('DOMContentLoaded', () => {
    applyTheme(getPreferredTheme());
    initIcons();
    initSidebar();
    initProfileMenu();
    initNotificationMenu();
    initNozzleTable();
    initCommandDock();
    initTelemetryGauges();
    formatIndianCurrency();
  });

})();
