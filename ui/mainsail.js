// VRTX inside Mainsail: the VRTX entry of the sidebar opens the page in Mainsail's
// main area (an iframe on the same address) instead of leaving Mainsail.
//
// The entry itself comes from .theme/navi.json, so without this script it is still a
// plain link. nginx adds this script to Mainsail's index.html on the way out
// (nginx-mainsail.conf); no file of Mainsail is changed. Any sidebar link to /vrtx/ or
// /vrtx-<NAME>/ on this address opens here, so one copy serves all printers.
//
// Idea: MedusaHC Mainsail (github.com/Irbis3D/MedusaHC-Mainsail).
// Part of VRTX (github.com/Slimohan/VRTX), GPL-3.0.
(() => {
  "use strict";
  if (window.vrtxEmbed || window.self !== window.top) return;
  window.vrtxEmbed = true;

  const DRAWER = ".v-navigation-drawer";
  const ACTIVE = "active-nav-item", CURRENT = "v-list-item--active";   // Mainsail's and Vuetify's highlight
  const PATH = /^\/(vrtx(?:-[A-Za-z0-9_-]+)?)\/?$/;
  let view = null;      // the section over Mainsail's main area, while open
  let name = "";        // vrtx or vrtx-<NAME>
  let muted = [];       // sidebar entries that lost their highlight to ours
  let observer = null;  // the size of the main area
  let theme = null;     // Mainsail's theme

  // "vrtx" for a link to /vrtx/ on this address, else ""
  function nameOf(link) {
    if (!link || !link.href) return "";
    let url;
    try { url = new URL(link.href, location.href); } catch (e) { return ""; }
    const m = url.origin === location.origin && url.pathname.match(PATH);
    return m ? m[1] : "";
  }
  const links = () => [...document.querySelectorAll(DRAWER + " a[href]")].filter(nameOf);

  // Mainsail's main area is .v-main; its padding is the space of the top bar and the sidebar.
  function place() {
    const main = document.querySelector(".v-main");
    if (!view || !main) return;
    const box = main.getBoundingClientRect();
    const css = getComputedStyle(main);
    const px = (key) => parseFloat(css[key]) || 0;
    const top = px("paddingTop"), left = box.left + px("paddingLeft");
    view.style.top = top + "px";
    view.style.left = left + "px";
    view.style.width = Math.max(0, box.right - px("paddingRight") - left) + "px";
    view.style.height = Math.max(0, window.innerHeight - top - px("paddingBottom")) + "px";
  }

  // Behind the page: Mainsail's background, its picture too. The page itself is transparent and
  // takes the rest of the theme from Mainsail (wearTheme in index.html).
  function dress() {
    const app = document.querySelector(".v-application"), main = document.querySelector(".v-main");
    if (!view || !app || !main) return;
    const back = getComputedStyle(main);
    view.style.background = getComputedStyle(app).backgroundColor;
    for (const key of ["backgroundImage", "backgroundSize", "backgroundPosition", "backgroundRepeat", "backgroundAttachment"]) {
      view.style[key] = back[key];
    }
    // an iframe is only transparent with the same colour scheme as its page
    view.firstChild.style.colorScheme = app.classList.contains("theme--light") ? "light" : "dark";
  }

  function highlight() {
    if (!view) return;
    for (const cls of [ACTIVE, CURRENT]) {
      for (const item of document.querySelectorAll(DRAWER + " ." + cls)) {
        if (nameOf(item) === name) continue;
        item.classList.remove(cls);
        muted.push([item, cls]);
      }
    }
    for (const item of links()) if (nameOf(item) === name) item.classList.add(ACTIVE);
  }

  function open(which) {
    if (view && name === which) return;
    const main = document.querySelector(".v-main");
    if (!main) { location.assign("/" + which + "/"); return; }
    drop();
    name = which;
    view = document.createElement("section");
    view.id = "vrtx-view";
    view.style.cssText = "position:fixed;z-index:4;overflow:hidden";
    const frame = document.createElement("iframe");
    frame.title = "VRTX";
    frame.style.cssText = "display:block;width:100%;height:100%;border:0";
    frame.src = "/" + which + "/";
    view.appendChild(frame);
    document.body.appendChild(view);
    document.documentElement.style.overflow = "hidden";   // no second scroll bar, of the page underneath
    observer = new ResizeObserver(place);
    observer.observe(main);
    window.addEventListener("resize", place);
    theme = new MutationObserver(dress);
    for (const sel of [".v-application", ".v-main"]) {
      theme.observe(document.querySelector(sel), { attributes: true, attributeFilter: ["class", "style"] });
    }
    place();
    dress();
    highlight();
    // #vrtx in the address: a reload comes back here and Back closes the page
    if (location.hash !== "#" + which) {
      pushState.call(history, history.state, "", location.pathname + location.search + "#" + which);
    }
  }

  // Takes the page away. The iframe goes too, so its polling and webcam stream stop.
  function drop() {
    if (!view) return;
    observer.disconnect();
    theme.disconnect();
    window.removeEventListener("resize", place);
    view.remove();
    view = null;
    document.documentElement.style.overflow = "";
    for (const item of links()) item.classList.remove(ACTIVE);
    for (const [item, cls] of muted) if (item.isConnected) item.classList.add(cls);
    muted = [];
  }
  function close() {
    if (!view) return;
    const hash = "#" + name;
    drop();
    if (location.hash === hash) {
      replaceState.call(history, history.state, "", location.pathname + location.search);
    }
  }

  // Mainsail changed its page (sidebar, logo, a button): show it.
  const pushState = history.pushState, replaceState = history.replaceState;
  history.pushState = function (...args) {
    // Mainsail moves the highlight itself when its page changes
    muted = [];
    close();
    return pushState.apply(this, args);
  };
  window.addEventListener("popstate", () => { if (view && location.hash !== "#" + name) drop(); });

  document.addEventListener("click", (ev) => {
    if (!ev.target.closest) return;
    // the logo does nothing in Mainsail when its dashboard is the page underneath
    if (view && ev.target.closest(".v-app-bar a[href='/']")) { close(); return; }
    const item = ev.target.closest(DRAWER + " .v-list-item");
    if (!item) return;
    const which = nameOf(item.closest("a[href]"));
    if (!which) { close(); return; }                    // also the entry of the page underneath
    if (ev.button || ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey) return;   // new tab or window
    ev.preventDefault();
    ev.stopPropagation();
    open(which);
    // on a phone the sidebar lies over the page: close it like Mainsail does
    const menu = document.querySelector(".v-app-bar .v-app-bar__nav-icon");
    if (menu && document.querySelector(DRAWER + "--is-mobile" + DRAWER + "--open")) menu.click();
  }, true);

  // Vue redraws the sidebar (printer state, collapse): keep the highlight on our entry.
  // And after a reload with #vrtx, open once Mainsail has drawn its sidebar.
  let wanted = (location.hash.match(/^#(vrtx(?:-[A-Za-z0-9_-]+)?)$/) || [])[1] || "";
  new MutationObserver(() => {
    if (wanted && links().some((item) => nameOf(item) === wanted)) {
      const which = wanted;
      wanted = "";
      open(which);
    }
    if (view && !links().some((item) => nameOf(item) === name && item.classList.contains(ACTIVE))) highlight();
  }).observe(document.documentElement, { childList: true, subtree: true, attributes: true, attributeFilter: ["class"] });
})();
