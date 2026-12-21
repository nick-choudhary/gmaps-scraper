"""Tests for website contact extraction (emails + social media URLs)."""

import pytest

from gmaps.website import (
    ContactInfo,
    WebsiteContactExtractor,
    decode_cfemail,
    extract_emails,
    extract_social_links,
    find_contact_pages,
    normalize_website_url,
)


class TestExtractEmails:
    def test_plain_email(self):
        html = "<p>Reach us at info@acmehvac.com today.</p>"
        assert extract_emails(html) == ["info@acmehvac.com"]

    def test_mailto_link(self):
        html = '<a href="mailto:Sales@Example-Biz.com?subject=Hi">Email us</a>'
        assert extract_emails(html) == ["sales@example-biz.com"]

    def test_deduplicates_case_insensitive(self):
        html = "info@shop.com INFO@shop.com Info@Shop.com"
        assert extract_emails(html) == ["info@shop.com"]

    def test_filters_image_filenames(self):
        html = '<img src="logo@2x.png"> contact@real.com <img src="hero@3x.jpg">'
        assert extract_emails(html) == ["contact@real.com"]

    def test_filters_junk_domains(self):
        html = "user@example.com trace@sentry.io real@business.net"
        assert extract_emails(html) == ["real@business.net"]

    def test_filters_example_local_part(self):
        html = "example@gmail.com orders@realcoffee.com"
        assert extract_emails(html) == ["orders@realcoffee.com"]

    def test_filters_hex_hash_locals(self):
        html = "0123456789abcdef0123456789abcdef@builds.example.io hi@ok.com"
        assert extract_emails(html) == ["hi@ok.com"]

    def test_cloudflare_obfuscated(self):
        # Encode "hi@x.co" with key 0x42
        key = 0x42
        email = "hi@x.co"
        encoded = bytes([key] + [ord(c) ^ key for c in email]).hex()
        html = f'<a data-cfemail="{encoded}">[protected]</a>'
        assert extract_emails(html) == ["hi@x.co"]

    def test_empty_html(self):
        assert extract_emails("") == []

    def test_normalizes_url_encoded_prefix_and_filters_placeholder(self):
        html = "%20inman@thetaylordocs.com inman@thetaylordocs.com email@youremail.com"

        assert extract_emails(html) == ["inman@thetaylordocs.com"]

    def test_website_context_rejects_unrelated_custom_domain_but_keeps_consumer_email(self):
        html = "info@thetaylordocs.com free.estimates@fullcoveragellc.com owner@gmail.com"

        assert extract_emails(html, website_url="https://thetaylordocs.com/buckhead") == [
            "info@thetaylordocs.com",
            "owner@gmail.com",
        ]

    def test_ignores_addresses_in_css_and_js(self):
        html = (
            "<style>/* font by fonts@latofonts.com */</style>"
            "<script>var dev = 'plugin@vendor.io';</script>"
            "<p>hello@acmehvac.com</p>"
        )
        assert extract_emails(html) == ["hello@acmehvac.com"]

    def test_keeps_json_ld_email(self):
        html = (
            '<script type="application/ld+json">{"@type":"LocalBusiness",'
            '"email":"office@acmehvac.com"}</script>'
        )
        assert extract_emails(html) == ["office@acmehvac.com"]

    def test_keeps_own_domain_email_inside_script(self):
        # site builders (Wix, Next.js) keep page text in script JSON
        html = '<script>window.__DATA__={"t":"Write to sales@acmehvac.com"}</script>'
        assert extract_emails(html, website_url="https://www.acmehvac.com/") == [
            "sales@acmehvac.com"
        ]

    def test_keeps_off_domain_mailto_with_website_context(self):
        html = '<a href="mailto:acme.office@acmemail.net">Email</a>'
        assert extract_emails(html, website_url="https://acmehvac.com") == [
            "acme.office@acmemail.net"
        ]

    def test_mailto_without_at_sign_is_ignored(self):
        assert extract_emails('<a href="mailto:">x</a>', website_url="https://a.com") == []


class TestDecodeCfemail:
    def test_roundtrip(self):
        key = 0x17
        email = "owner@business.org"
        encoded = bytes([key] + [ord(c) ^ key for c in email]).hex()
        assert decode_cfemail(encoded) == email

    def test_invalid_hex(self):
        assert decode_cfemail("zzzz") is None

    def test_garbage_bytes(self):
        assert decode_cfemail("00ff00ff") is None


class TestExtractSocialLinks:
    def test_linkedin_company(self):
        html = '<a href="https://www.linkedin.com/company/acme-hvac/">LinkedIn</a>'
        links = extract_social_links(html)
        assert links["linkedin"] == "https://www.linkedin.com/company/acme-hvac"

    def test_linkedin_personal(self):
        html = '<a href="https://linkedin.com/in/jane-doe">me</a>'
        assert "linkedin" in extract_social_links(html)

    def test_all_major_platforms(self):
        html = """
        <a href="https://www.facebook.com/acmehvac">f</a>
        <a href="https://www.instagram.com/acmehvac/">i</a>
        <a href="https://x.com/acmehvac">x</a>
        <a href="https://www.youtube.com/@acmehvac">y</a>
        <a href="https://www.tiktok.com/@acmehvac">t</a>
        <a href="https://t.me/acmehvac">tg</a>
        """
        links = extract_social_links(html)
        for platform in ("facebook", "instagram", "twitter", "youtube", "tiktok", "telegram"):
            assert platform in links, platform

    def test_rejects_share_links(self):
        html = """
        <a href="https://www.facebook.com/sharer/sharer.php?u=http://x.com">share</a>
        <a href="https://twitter.com/intent/tweet?url=http://x.com">tweet</a>
        <a href="https://www.linkedin.com/company/real-co">real</a>
        """
        links = extract_social_links(html)
        assert "facebook" not in links
        assert "twitter" not in links
        assert links["linkedin"].endswith("/real-co")

    def test_strips_tracking_query(self):
        html = '<a href="https://www.instagram.com/shop/?utm_source=web&hl=en">ig</a>'
        assert extract_social_links(html)["instagram"] == "https://www.instagram.com/shop"

    def test_whatsapp_keeps_number(self):
        html = '<a href="https://wa.me/15551234567?text=hi">wa</a>'
        assert "wa.me/15551234567" in extract_social_links(html)["whatsapp"]

    def test_first_link_wins(self):
        html = """
        <a href="https://www.facebook.com/first-page">1</a>
        <a href="https://www.facebook.com/second-page">2</a>
        """
        assert extract_social_links(html)["facebook"].endswith("/first-page")

    def test_no_links(self):
        assert extract_social_links("<p>No socials here</p>") == {}

    def test_facebook_profile_id_kept(self):
        html = '<a href="https://www.facebook.com/profile.php?id=100063612345678&ref=x">FB</a>'
        assert extract_social_links(html)["facebook"] == (
            "https://www.facebook.com/profile.php?id=100063612345678"
        )


class TestFindContactPages:
    def test_finds_contact_page(self):
        html = '<a href="/contact-us">Contact</a><a href="/menu">Menu</a>'
        pages = find_contact_pages(html, "https://acme.com")
        assert pages == ["https://acme.com/contact-us"]

    def test_same_domain_only(self):
        html = '<a href="https://other-site.com/contact">External</a>'
        assert find_contact_pages(html, "https://acme.com") == []

    def test_www_variant_is_same_domain(self):
        html = '<a href="https://www.acme.com/about">About</a>'
        pages = find_contact_pages(html, "https://acme.com")
        assert pages == ["https://www.acme.com/about"]

    def test_limit(self):
        html = "".join(f'<a href="/contact-{i}">c</a>' for i in range(5))
        assert len(find_contact_pages(html, "https://acme.com", limit=2)) == 2

    def test_skips_mailto_and_anchors(self):
        html = '<a href="mailto:contact@a.com">m</a><a href="#contact">a</a>'
        assert find_contact_pages(html, "https://acme.com") == []


class TestNormalizeWebsiteUrl:
    def test_adds_scheme(self):
        assert normalize_website_url("acme.com") == "https://acme.com"

    def test_keeps_existing_scheme(self):
        assert normalize_website_url("http://acme.com") == "http://acme.com"

    def test_empty(self):
        assert normalize_website_url("") == ""


class TestAutoParams:
    def test_concurrency_scales_with_batch(self):
        c_small, _, _ = WebsiteContactExtractor.auto_params(10)
        c_big, _, _ = WebsiteContactExtractor.auto_params(5000)
        assert c_big > c_small

    def test_concurrency_capped(self):
        c, _, _ = WebsiteContactExtractor.auto_params(1_000_000)
        assert c <= WebsiteContactExtractor._MAX_CONCURRENCY

    def test_concurrency_floor(self):
        c, _, _ = WebsiteContactExtractor.auto_params(1)
        assert c >= 4

    def test_timeout_shrinks_for_large_batches(self):
        _, t_small, _ = WebsiteContactExtractor.auto_params(20)
        _, t_big, _ = WebsiteContactExtractor.auto_params(5000)
        assert t_big < t_small

    def test_large_batch_fetches_single_page(self):
        _, _, pages = WebsiteContactExtractor.auto_params(5000)
        assert pages == 1

    def test_small_batch_fetches_multiple_pages(self):
        _, _, pages = WebsiteContactExtractor.auto_params(10)
        assert pages >= 2

    def test_zero_is_safe(self):
        c, t, p = WebsiteContactExtractor.auto_params(0)
        assert c >= 4 and t > 0 and p >= 1


class TestConfigureForBatch:
    def test_auto_applied_without_overrides(self):
        ext = WebsiteContactExtractor()
        ext.configure_for_batch(5000)
        expected_c, expected_t, expected_p = WebsiteContactExtractor.auto_params(5000)
        assert ext.concurrency == expected_c
        assert ext._base_timeout == expected_t
        assert ext.max_pages == expected_p

    def test_overrides_respected(self):
        ext = WebsiteContactExtractor(timeout=30.0, concurrency=2, max_pages=5)
        ext.configure_for_batch(5000)  # would otherwise force 1 page, 5s
        assert ext.concurrency == 2
        assert ext._base_timeout == 30.0
        assert ext.max_pages == 5

    def test_reconfigure_between_batches(self):
        ext = WebsiteContactExtractor()
        ext.configure_for_batch(10)
        small_c = ext.concurrency
        ext.configure_for_batch(5000)
        assert ext.concurrency > small_c


class TestAdaptiveTimeout:
    def test_returns_base_before_enough_samples(self):
        ext = WebsiteContactExtractor()
        ext.configure_for_batch(100)
        assert ext._effective_timeout() == ext._base_timeout

    def test_tightens_with_fast_samples(self):
        ext = WebsiteContactExtractor(timeout=10.0)
        ext.configure_for_batch(100)
        ext._latencies = [0.5] * 20
        eff = ext._effective_timeout()
        assert eff < 10.0
        assert eff >= ext._MIN_TIMEOUT

    def test_never_below_floor(self):
        ext = WebsiteContactExtractor(timeout=10.0)
        ext.configure_for_batch(100)
        ext._latencies = [0.01] * 20
        assert ext._effective_timeout() == ext._MIN_TIMEOUT

    def test_never_above_base(self):
        ext = WebsiteContactExtractor(timeout=8.0)
        ext.configure_for_batch(100)
        ext._latencies = [50.0] * 20  # very slow samples
        assert ext._effective_timeout() <= 8.0


class TestParsedPlaceIntegration:
    def test_contact_fields_in_to_dict(self):
        from gmaps.rpc.parser import ParsedPlace

        p = ParsedPlace(
            name="Acme",
            emails=["info@acme.com"],
            social_links={"linkedin": "https://linkedin.com/company/acme"},
        )
        d = p.to_dict()
        assert d["contact"]["emails"] == ["info@acme.com"]
        assert d["contact"]["social_links"]["linkedin"].endswith("/acme")

    def test_empty_contacts_omitted(self):
        from gmaps.rpc.parser import ParsedPlace

        d = ParsedPlace(name="Acme", phone="555").to_dict()
        assert "emails" not in d.get("contact", {})
        assert "social_links" not in d.get("contact", {})


class TestContactBudget:
    @pytest.mark.asyncio
    async def test_max_contacts_limits_attempts_not_places(self):
        from gmaps.rpc.parser import ParsedPlace

        class RecordingExtractor(WebsiteContactExtractor):
            def __init__(self):
                super().__init__()
                self.attempted: list[str] = []

            async def extract(self, website_url: str) -> ContactInfo:
                self.attempted.append(website_url)
                return ContactInfo(
                    website=website_url,
                    emails=[f"hello@{website_url.removeprefix('https://')}"],
                    pages_fetched=[website_url],
                    email_sources={f"hello@{website_url.removeprefix('https://')}": website_url},
                )

        places = [
            ParsedPlace(name="First", place_id="one", website="https://first.example"),
            ParsedPlace(name="Second", place_id="two", website="https://second.example"),
            ParsedPlace(name="No site", place_id="three"),
        ]
        extractor = RecordingExtractor()

        results = await extractor.extract_batch(places, max_contacts=1)

        assert extractor.attempted == ["https://first.example"]
        assert len(results) == 3
        assert places[0].contact_status == "completed"
        assert places[0].contact_attempted_at.endswith("+00:00")
        assert places[1].contact_status == "not_attempted_limit"
        assert places[2].contact_status == "not_eligible_no_website"
        assert places[0].emails == ["hello@first.example"]
        assert places[0].contact_sources["emails"]["hello@first.example"] == (
            "https://first.example"
        )


class _PageFetcher:
    """Fetcher stand-in serving canned HTML per URL; records calls."""

    def __init__(self, name, pages):
        self.name = name
        self.pages = pages
        self.calls: list[str] = []

    def is_available(self):
        return True

    async def open(self):
        pass

    async def close(self):
        pass

    async def fetch(self, url, timeout):
        from gmaps.fetchers import FetchResult

        self.calls.append(url)
        html = self.pages.get(url.rstrip("/"))
        if html is None:
            return FetchResult(url=url, status="failed", error="HTTP 403", provider=self.name)
        return FetchResult(url=url, text=html, provider=self.name)


class TestRenderPass:
    async def _run(self, http_pages, render_pages):
        from gmaps.fetchers import FetcherChain

        http = _PageFetcher("http", http_pages)
        render = _PageFetcher("render", render_pages)
        async with WebsiteContactExtractor(
            fetcher_chain=FetcherChain([http]), render_fetcher=render
        ) as ex:
            info = await ex.extract("https://acme.com")
        return info, render

    async def test_skipped_when_http_found_email(self):
        info, render = await self._run({"https://acme.com": "<p>hi@acme.com</p>"}, {})
        assert info.emails == ["hi@acme.com"]
        assert render.calls == [] and info.used_render is False

    async def test_used_when_http_found_no_email(self):
        info, render = await self._run(
            {"https://acme.com": "<div id=app></div>"},
            {"https://acme.com": "<p>Email hi@acme.com</p>"},
        )
        assert info.emails == ["hi@acme.com"]
        assert render.calls == ["https://acme.com"] and info.used_render is True

    async def test_rendered_homepage_clears_http_error(self):
        info, _ = await self._run({}, {"https://acme.com": "<p>hi@acme.com</p>"})
        assert info.emails == ["hi@acme.com"] and info.error == ""

    async def test_http_error_kept_when_render_also_fails(self):
        info, _ = await self._run({}, {})
        assert info.emails == [] and "403" in info.error

    async def test_render_follows_contact_page(self):
        info, _ = await self._run(
            {"https://acme.com": "<p>nothing</p>"},
            {
                "https://acme.com": '<a href="/contact">Contact</a>',
                "https://acme.com/contact": "<p>office@acme.com</p>",
            },
        )
        assert info.emails == ["office@acme.com"]
        assert info.email_sources["office@acme.com"] == "https://acme.com/contact"


class _RedirectFetcher(_PageFetcher):
    """Serves pages and reports the homepage as redirected to another domain."""

    def __init__(self, pages, redirect_to):
        super().__init__("http", pages)
        self.redirect_to = redirect_to

    async def fetch(self, url, timeout):
        result = await super().fetch(url, timeout)
        if result.ok and url.rstrip("/") == "https://davidcreechmd.com":
            result.final_url = self.redirect_to
        return result


class TestRedirectedSite:
    async def test_redirect_target_domain_counts_as_own(self):
        from gmaps.fetchers import FetcherChain

        http = _RedirectFetcher(
            {
                "https://davidcreechmd.com": (
                    '<p>alicia@creechmd.com</p><a href="/contact-us">Contact</a>'
                ),
                "https://creechmd.com/contact-us": "<p>office@creechmd.com</p>",
            },
            redirect_to="https://creechmd.com/",
        )
        async with WebsiteContactExtractor(fetcher_chain=FetcherChain([http])) as ex:
            info = await ex.extract("https://davidcreechmd.com")
        assert info.emails == ["alicia@creechmd.com", "office@creechmd.com"]
        assert "https://creechmd.com/contact-us" in http.calls
