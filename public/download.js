(() => {
  const REPO = "Seeb04/spotidownloader";
  const RELEASE_PAGE = `https://github.com/${REPO}/releases/latest`;
  const trigger = document.getElementById("download-btn");
  const dialog = document.getElementById("download-dialog");
  const confirm = document.getElementById("download-confirm");
  const cancel = document.getElementById("download-cancel");
  const status = document.getElementById("download-status");
  const meta = document.getElementById("download-meta");
  if (!trigger || !dialog || !confirm || !cancel || typeof dialog.showModal !== "function") return;

  // Resolve the actual installer URL from the latest release so a renamed
  // asset does not turn the button into a 404.
  fetch(`https://api.github.com/repos/${REPO}/releases/latest`, {
    headers: { Accept: "application/vnd.github+json" },
  })
    .then((response) => (response.ok ? response.json() : null))
    .then((release) => {
      const assets = (release && Array.isArray(release.assets) ? release.assets : []).filter(
        (asset) => typeof asset.name === "string" && asset.name.toLowerCase().endsWith(".exe"),
      );
      if (!assets.length) return;
      assets.sort((a, b) => (b.size || 0) - (a.size || 0)); // the WebView2 bundle is the big one
      const named = assets.find((asset) => /webview2/i.test(asset.name));
      const asset = named || assets[0];
      if (!asset || !asset.browser_download_url) return;
      trigger.href = asset.browser_download_url;
      confirm.href = asset.browser_download_url;
      if (meta && asset.size) meta.textContent = `Windows 10 or 11 · ${Math.round(asset.size / (1024 * 1024))} MB · Includes WebView2`;
    })
    .catch(() => {});

  trigger.addEventListener("click", (event) => {
    event.preventDefault();
    dialog.showModal();
  });

  cancel.addEventListener("click", () => dialog.close());

  confirm.addEventListener("click", () => {
    dialog.close();
    status.textContent = "Download started. Check your Downloads folder when it finishes.";
  });
})();
