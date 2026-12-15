'use strict';

// Storage can be unavailable in embedded or private browsers.
function readPreference(key) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}
function savePreference(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch {
    // Keep the selection for the current page.
  }
}

// Run before the stylesheet loads so page navigation keeps the selected palette.
function applyTheme(value) {
  const theme = ['light', 'dark', 'marketplace'].includes(value) ? value : 'marketplace';
  document.documentElement.dataset.theme = theme;
  document.querySelector('meta[name="theme-color"]').content = {
    light: '#ffffff',
    dark: '#101116',
    marketplace: '#100b20',
  }[theme];
}
applyTheme(readPreference('theme'));
