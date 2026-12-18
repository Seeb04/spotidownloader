import re
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "cadence" / "web"


class UiContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (WEB / "index.html").read_text(encoding="utf-8")
        cls.js = (WEB / "app.js").read_text(encoding="utf-8")
        cls.css = (WEB / "styles.css").read_text(encoding="utf-8")
        cls.favicon = (WEB / "favicon.svg").read_text(encoding="utf-8")

    def test_removed_marketing_copy_is_gone(self):
        banned = [
            "Keep what moves you",
            "Your next listen starts here",
            "Nothing downloading yet",
            "Nothing downloads until you press Download",
            "Local & private",
            "Cadence",
            "Cadence has stopped",
            "Quit app",
            "Change link",
            "Merged into MP4",
            "at 320 kbps with title, artist and cover art",
            "Your next listen",
            "Nothing is uploaded",
            "Start with a link",
            "Music & video downloader",
        ]
        combined = self.html + "\n" + self.js
        for phrase in banned:
            with self.subTest(phrase=phrase):
                self.assertNotIn(phrase, combined)

    def test_plain_required_copy_is_present(self):
        required_html = [
            "<title>Ninaman Downloader</title>",
            "<h1>Ninaman Downloader</h1>",
            "Download audio and video from Spotify, YouTube, and other sites.",
            "No link loaded.",
            "No active download.",
            "No recent downloads.",
            ">Link</label>",
            "Paste a link",
            "Download as",
            "Audio format",
            "Video quality",
            ">Log</span>",
            'id="sites-dropdown"',
            "<span>Supported sites</span>",
            'id="copy-log-btn">Copy log</button>',
            'id="save-log-btn">Save to file</button>',
        ]
        for phrase in required_html:
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, self.html)
        self.assertIn("Spotify links are audio only.", self.js)
        self.assertIn("Download complete.", self.js)
        self.assertIn("No link", self.html)
        for token in ["copy-log-btn", "save-log-btn", "buildLogText"]:
            with self.subTest(token=token):
                self.assertIn(token, self.js)

    def test_supported_sites_dropdown_lists_services(self):
        sites = [
            "Spotify", "YouTube", "Instagram", "X (Twitter)", "TikTok", "SoundCloud", "Vimeo",
            "Bandcamp", "Dailymotion", "Twitch", "Facebook", "Reddit", "Pinterest", "Snapchat",
            "LinkedIn", "Bilibili", "Niconico", "Mixcloud", "Audiomack", "Internet Archive", "TED",
            "Streamable", "Rumble", "Kick",
        ]
        for site in sites:
            with self.subTest(site=site):
                self.assertIn(f"<li>{site}</li>", self.html)
        self.assertIn("Plus thousands more via yt-dlp.", self.html)
        self.assertIn("sites-toggle .chevron", self.css)
        self.assertIn("sitesDropdown", self.js)

    def test_batch_download_controls_are_present(self):
        required_html = [
            'id="link-plus-btn"',
            'id="link-more-menu"',
            'id="batch-start-btn"',
            'id="batch-panel"',
            'id="batch-slots"',
            'id="batch-add-btn"',
            'id="batch-exit-btn"',
            'id="batch-download-btn"',
            'id="batch-jobs"',
            "<span>Batch download</span>",
            'id="batch-add-label">Add link</span>',
            'id="batch-download-btn-label">Download all</span>',
            ">Exit batch</button>",
            "Resuming active downloads.",
            '<symbol id="i-plus"',
            '<symbol id="i-minus"',
        ]
        for token in required_html:
            with self.subTest(html=token):
                self.assertIn(token, self.html)
        for token in [
            "MAX_BATCH_SLOTS = 5",
            "/api/jobs/batch",
            "Download all (${nonEmpty})",
            'remove.appendChild(icon("minus"));',
            "hasActiveBatchJobs",
            "resumeBatchJobs",
        ]:
            with self.subTest(js=token):
                self.assertIn(token, self.js)
        for token in [".batch-slot", ".slot-remove-btn", ".slot-status", ".batch-job-pill", ".batch-footer"]:
            with self.subTest(css=token):
                self.assertIn(token, self.css)

    def test_web_browser_download_controls_are_present(self):
        banned_html = [
            'id="destination-prompt"',
            'id="output-folder-path"',
            'id="open-folder-btn"',
            'id="batch-browse-btn"',
            'id="header-change-folder"',
            'id="header-open-folder"',
            'id="reset-settings-btn"',
            'id="ask-destination-btn"',
            ">Save to<",
            ">Open folder<",
        ]
        for token in banned_html:
            with self.subTest(banned_html=token):
                self.assertNotIn(token, self.html)
        banned_js = [
            "pick-folder",
            "/api/reveal",
            "/api/settings/reset",
            "/api/clear-history",
            "destinationPrompt",
            "destination_choice",
            "output_dir",
            "Output folder:",
            "open-folder-btn",
            "revealFolder",
        ]
        for token in banned_js:
            with self.subTest(banned_js=token):
                self.assertNotIn(token, self.js)
        banned_css = [".output-folder-bar", ".destination-prompt", ".destination-row", ".destination-field"]
        for token in banned_css:
            with self.subTest(banned_css=token):
                self.assertNotIn(token, self.css)

        self.assertIn('<script src="/config.js"></script>', self.html)
        self.assertLess(
            self.html.index('<script src="/config.js"></script>'),
            self.html.index('<script src="/assets/app.js"'),
        )
        for token in [
            'id="download-file-btn"',
            "<span>Download</span>",
            'id="copy-log-btn">Copy log</button>',
            'id="save-log-btn">Save to file</button>',
        ]:
            with self.subTest(required_html=token):
                self.assertIn(token, self.html)
        for token in [
            "NINAMAN_CONFIG",
            "apiBase",
            "X-Client-Id",
            "ninaman.client.v1",
            "/api/thumbnail",
            "download-file-btn",
            "download.url",
            "Blob",
            "NinamanDownloader-log-",
            "ninaman.history.v1",
            "NinamanInititated",
        ]:
            with self.subTest(required_js=token):
                self.assertIn(token, self.js)

    def test_browser_only_and_removed_dom_is_gone(self):
        removed_ids = ["goodbye", "tool-chips", "quit-btn", "footer-version", "clear-url-btn", "url-hint", "change-link-btn", "download-note", "job-open-folder", "log-count", "app-shell"]
        # app-shell itself stays as the layout wrapper; the rest must be gone.
        removed_ids.remove("app-shell")
        for element_id in removed_ids:
            with self.subTest(id=element_id):
                self.assertNotIn(f'id="{element_id}"', self.html)
        for token in ["/api/health", "/api/shutdown", "handleQuit", "renderHealth", "open_url_in_browser", "window.confirm"]:
            with self.subTest(token=token):
                self.assertNotIn(token, self.js)


class ThemeContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.css = (WEB / "styles.css").read_text(encoding="utf-8").lower()
        cls.favicon = (WEB / "favicon.svg").read_text(encoding="utf-8").lower()
        cls.html = (WEB / "index.html").read_text(encoding="utf-8").lower()

    def test_old_palette_values_are_gone(self):
        old_values = [
            "#f4f2ed", "#eeece6", "#fbfaf7", "#fcfbf8", "#f5f2ec",
            "#102f5c", "#0a1f3f", "#174077", "#245594", "#e4ecf6", "#f0f5fa", "#143a6d", "#0e2c52",
            "#b08a52", "#7a5c32", "#e8d2ae", "#f5eee2", "#8a6a3b",
            "#1d7355", "#238262", "#e7f2ec", "#c8e1d4", "#175c43",
            "#ae3128", "#7e1f19", "#fbeeec", "#ebc7c2", "#a92e26",
        ]
        for hex_value in old_values:
            with self.subTest(color=hex_value):
                self.assertNotIn(hex_value, self.css)
                self.assertNotIn(hex_value, self.favicon)
                self.assertNotIn(hex_value, self.html)

    def test_new_dark_purple_tokens_are_present(self):
        for token in ["--bg: #0b0b0d", "--bg-panel: #141417", "--bg-panel-2: #1a1a1f", "--accent: #a66bff", "--accent-hover: #b988ff", "--text: #f3f3f5", "--text-muted: #9494a1"]:
            with self.subTest(token=token):
                self.assertIn(token, self.css)
        self.assertIn("#a66bff", self.favicon)
        self.assertIn("#141417", self.favicon)
        self.assertIn('<meta name="theme-color" content="#0b0b0d">', self.html)
        self.assertIn('<meta name="color-scheme" content="dark">', self.html)

    def test_old_typography_and_decorative_art_are_gone(self):
        self.assertNotIn("georgia", self.css)
        self.assertNotIn("font-display", self.css)
        for token in ["sleeve", "vinyl", "eq-bar", "session-art", "brand-mark", "disc-groove", "privacy-chip", "goodbye", "footer-mark", "tool-chip"]:
            with self.subTest(token=token):
                self.assertNotIn(token, self.css)

    def test_only_current_palette_hexes_are_used(self):
        allowed = {
            "#0b0b0d", "#141417", "#1a1a1f", "#0f0f12", "#202027", "#2a2a32", "#3b3b46", "#f3f3f5",
            "#c4c4ce", "#9494a1", "#a66bff", "#b988ff", "#8f56ee", "#63d9a6", "#ff7186", "#efc35a",
            "#26262e", "#70707c", "#55555f",
        }
        found = set(re.findall(r"#[0-9a-f]{6}\b", self.css))
        unexpected = found - allowed
        self.assertEqual(unexpected, set(), f"unexpected colors in styles.css: {sorted(unexpected)}")


if __name__ == "__main__":
    unittest.main()
