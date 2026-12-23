'use strict';

(() => {
  // The launcher gives its port and token. The link can lead to this computer only.
  const launcher = /^(\d{1,5})\.([\w-]+)$/.exec(new URLSearchParams(location.search).get('launcher'));
  const link = document.querySelector('.back');
  if (launcher) {
    link.href = `http://127.0.0.1:${launcher[1]}/#${launcher[2]}`;
    link.hidden = false;
  }
  // Keep the job and the way back when the user changes between photos and videos.
  for (const page of document.querySelectorAll('nav a')) page.href = page.getAttribute('href') + location.search;
})();
