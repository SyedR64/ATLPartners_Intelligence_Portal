/* ATL Partners · one theme for the shell (app.html) and every tool (assets/system.css §2).
   Load it as the first script in <head>, before the stylesheets, so a dark page never flashes light.
   html[data-sys-theme] is "light" (the default) or "dark"; an explicit choice is saved under localStorage "atl-theme"
   and every open page (the shell and the tools inside it) follows through the storage event.
   ?embed=1 marks a tool shown inside the shell (html[data-embed]): its own title line steps aside.             */
(function () {
  'use strict';
  var KEY = 'atl-theme', h = document.documentElement, fns = [];
  function saved() { try { var s = localStorage.getItem(KEY); if (s === 'dark' || s === 'light') return s; } catch (e) { } return 'light'; }
  function apply(t) {
    h.setAttribute('data-sys-theme', t);
    var m = document.querySelector('meta[name="theme-color"]');
    if (m) m.setAttribute('content', t === 'dark' ? '#0c0e11' : '#eef0f2');
    fns.forEach(function (fn) { try { fn(t); } catch (e) { } });
  }
  apply(saved());
  if (/[?&]embed=1\b/.test(location.search)) h.setAttribute('data-embed', '');
  /* Esri grey basemaps: light grey on the light theme, dark grey on the dark one (no labels baked into the dark tiles) */
  var TILES = {
    dark: 'https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}',
    light: 'https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}'
  };
  window.ATLTheme = {
    get: function () { return h.getAttribute('data-sys-theme') || 'light'; },
    set: function (t) { try { localStorage.setItem(KEY, t); } catch (e) { } apply(t); },
    toggle: function () { this.set(this.get() === 'dark' ? 'light' : 'dark'); },
    onChange: function (fn) { fns.push(fn); },
    tileUrl: function () { return TILES[this.get()]; },
    tileAttribution: 'Tiles &copy; Esri',
    /* a Leaflet base layer that swaps between the two greys in place when the theme changes */
    baseLayer: function (L, opts) {
      var layer = L.tileLayer(TILES[this.get()], Object.assign({ maxZoom: 16, attribution: this.tileAttribution }, opts || {}));
      this.onChange(function (t) { layer.setUrl(TILES[t]); });
      return layer;
    }
  };
  window.addEventListener('storage', function (e) { if (e.key === KEY && (e.newValue === 'dark' || e.newValue === 'light')) apply(e.newValue); });
})();
