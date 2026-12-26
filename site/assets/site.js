/* Ruopu 官网交互：主题切换、移动导航、滚动状态、代码复制、文档筛选与入场动效 */

(function () {
  'use strict';

  var root = document.documentElement;
  var storageKey = 'ruopu-site-theme';

  function currentTheme() {
    return root.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
  }

  function setTheme(theme) {
    root.setAttribute('data-theme', theme);
    try {
      localStorage.setItem(storageKey, theme);
    } catch (error) {
      /* 忽略隐私模式下的存储限制 */
    }
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', theme === 'dark' ? '#0a0e16' : '#f4f6fa');
    document.querySelectorAll('.theme-toggle').forEach(function (button) {
      button.setAttribute('aria-label', theme === 'dark' ? '切换到浅色主题' : '切换到深色主题');
      button.setAttribute('title', theme === 'dark' ? '切换到浅色主题' : '切换到深色主题');
    });
  }

  setTheme(currentTheme());

  document.addEventListener('DOMContentLoaded', function () {
    var header = document.querySelector('.site-header');
    var navToggle = document.querySelector('.nav-toggle');
    var nav = document.querySelector('.site-nav');

    function onScroll() {
      if (header) header.classList.toggle('is-scrolled', window.scrollY > 8);
    }
    onScroll();
    window.addEventListener('scroll', onScroll, { passive: true });

    document.querySelectorAll('.theme-toggle').forEach(function (button) {
      button.addEventListener('click', function () {
        setTheme(currentTheme() === 'dark' ? 'light' : 'dark');
      });
    });

    if (navToggle && nav) {
      navToggle.addEventListener('click', function () {
        var open = nav.classList.toggle('is-open');
        navToggle.setAttribute('aria-expanded', open ? 'true' : 'false');
      });
      nav.querySelectorAll('a').forEach(function (link) {
        link.addEventListener('click', function () {
          nav.classList.remove('is-open');
          navToggle.setAttribute('aria-expanded', 'false');
        });
      });
      document.addEventListener('keydown', function (event) {
        if (event.key === 'Escape' && nav.classList.contains('is-open')) {
          nav.classList.remove('is-open');
          navToggle.setAttribute('aria-expanded', 'false');
          navToggle.focus();
        }
      });
    }

    // 模拟工作台里的 96 格运行灯带（每格 15 分钟），仅用于界面示意。
    var band = document.querySelector('[data-run-band]');
    if (band && !band.children.length) {
      var pattern = [0, 0, 1, 1, 2, 1, 0, 0, 1, 2, 1, 0, 3, 1, 1, 0, 0, 2, 1, 1, 0, 0, 1, 2];
      for (var i = 0; i < 96; i++) {
        var cell = document.createElement('i');
        var state = pattern[(i * 7 + 3) % pattern.length];
        if (i > 12 && state === 1) cell.className = 'ok';
        else if (i > 20 && state === 2) cell.className = 'busy';
        else if (i === 29 || i === 64) cell.className = 'warn';
        band.appendChild(cell);
      }
    }

    document.querySelectorAll('[data-copy]').forEach(function (button) {
      button.addEventListener('click', function () {
        var target = document.querySelector(button.getAttribute('data-copy'));
        if (!target) return;
        var text = target.innerText || '';
        var done = function () {
          var original = button.textContent;
          button.textContent = '已复制';
          window.setTimeout(function () {
            button.textContent = original;
          }, 1500);
        };
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(text).then(done).catch(function () {});
        } else {
          var area = document.createElement('textarea');
          area.value = text;
          area.style.position = 'fixed';
          area.style.opacity = '0';
          document.body.appendChild(area);
          area.select();
          try {
            document.execCommand('copy');
            done();
          } catch (error) {
            /* 忽略复制失败 */
          }
          document.body.removeChild(area);
        }
      });
    });

    var search = document.querySelector('[data-doc-search]');
    if (search) {
      var cards = Array.prototype.slice.call(document.querySelectorAll('[data-doc-card]'));
      var sections = Array.prototype.slice.call(document.querySelectorAll('[data-doc-section]'));
      var count = document.querySelector('[data-doc-count]');
      var empty = document.querySelector('[data-doc-empty]');
      var applyFilter = function () {
        var query = search.value.trim().toLowerCase();
        var visible = 0;
        cards.forEach(function (card) {
          var text = (card.textContent || '').toLowerCase();
          var match = !query || text.indexOf(query) !== -1;
          card.style.display = match ? '' : 'none';
          if (match) visible++;
        });
        sections.forEach(function (section) {
          var any = section.querySelector('[data-doc-card]:not([style*="none"])');
          section.style.display = any ? '' : 'none';
        });
        if (count) count.textContent = '显示 ' + visible + ' / ' + cards.length + ' 条';
        if (empty) empty.classList.toggle('is-visible', visible === 0);
      };
      search.addEventListener('input', applyFilter);
      applyFilter();
    }

  });
})();
