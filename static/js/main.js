/* Global UI behaviours (progressive enhancement only — the site works without JS). */
(function () {
  'use strict';

  // Mobile nav
  var toggle = document.getElementById('navToggle');
  var menu = document.getElementById('mobileNav');
  if (toggle && menu) {
    toggle.addEventListener('click', function () {
      var open = menu.hidden;
      menu.hidden = !open;
      toggle.setAttribute('aria-expanded', String(open));
    });
  }

  // Auto-dismiss success flashes
  document.querySelectorAll('.flash-success').forEach(function (el) {
    setTimeout(function () {
      el.style.transition = 'opacity .5s';
      el.style.opacity = '0';
      setTimeout(function () { el.remove(); }, 600);
    }, 6000);
  });

  // Confirmation for destructive actions: <form data-confirm="...">
  document.querySelectorAll('form[data-confirm]').forEach(function (form) {
    form.addEventListener('submit', function (e) {
      if (!window.confirm(form.getAttribute('data-confirm') || 'Are you sure?')) {
        e.preventDefault();
      }
    });
  });

  // Currency-free simple helper: show inline "other amount" when selected
  document.querySelectorAll('[data-toggle-target]').forEach(function (control) {
    var toggle = function () {
      var target = document.getElementById(control.getAttribute('data-toggle-target'));
      if (target) {
        target.hidden = control.value !== control.getAttribute('data-toggle-value');
      }
    };
    control.addEventListener('change', toggle);
    toggle();
  });
})();
