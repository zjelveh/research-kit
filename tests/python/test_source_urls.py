"""What a link keeps before it is written to the committed index (source library spec §3), and which page titles are
an error's or a robot check's (§4.2). Every link, name and address here is invented."""
import pytest

import source_files
from source_files import clean_url

# (given, kept): privacy wins over a precise link.
LINKS = [
    ("https://www.dropbox.com/scl/fi/abc123/paper.pdf?rlkey=SECRETRLKEY&dl=1", ""),        # a private share link
    ("https://drive.example.org/file/d/1AbC/view?usp=sharing&resourcekey=0-SECRETRK",
     "https://drive.example.org/file/d/1AbC/view?usp=sharing"),
    ("https://example.org/cb?code=OAUTHCODE&state=x", "https://example.org/cb?state=x"),
    ("https://example.org/paper.pdf?__cf_chl_tk=CFTOKEN", "https://example.org/paper.pdf"),
    ("https://example.org/pii/S0/pdfft?md5=SIGMD5&pid=1-s2.0", "https://example.org/pii/S0/pdfft?pid=1-s2.0"),
    ("https://example.org/file.pdf?hash=SIGHASH&e=1700000000", "https://example.org/file.pdf"),
    ("https://example.org/file.pdf?e=1700000000", "https://example.org/file.pdf?e=1700000000"),
    ("https://example.org/x.pdf?nonce=N&s=SIG", "https://example.org/x.pdf"),
    ("https://example.org/search?s=widgets", "https://example.org/search?s=widgets"),
    ("https://example.org/dl?id=jane.doe@example.org&n=2", "https://example.org/dl?n=2"),
    ("https://example.org/dl?mail=jane.doe%40example.org", "https://example.org/dl"),
    ("https://example.org/dl?to=jane.doe%40example.org", "https://example.org/dl"),
    ("https://cdn.example.org/x.pdf?Policy=POL&Key-Pair-Id=K&Signature=S", "https://cdn.example.org/x.pdf"),
    ("https://storage.example.org/b/o.pdf?GoogleAccessId=svc@proj.example.org&Expires=1&Signature=S",
     "https://storage.example.org/b/o.pdf"),
    ("https://acct.example.org/c/x.pdf?sv=2020&se=2026&sp=r&sig=SASSIG",
     "https://acct.example.org/c/x.pdf?sv=2020&se=2026&sp=r"),
    ("https://example.org/x.pdf?X-Amz-Security-Token=TOK&X-Amz-Signature=S", "https://example.org/x.pdf"),
    ("https://example.org/x.pdf?x%2Damz%2Dsignature=S", "https://example.org/x.pdf"),
    ("https://example.org/x.pdf?Signature%3DS=1", "https://example.org/x.pdf"),
    ("https://example.org/x.pdf#access_token=FRAG", "https://example.org/x.pdf"),
    ("https://example.org/a?id=7&keywords=town#page=3", "https://example.org/a?id=7&keywords=town"),
    ("https://example.org/x.pdf?accessToken=T&id=7", "https://example.org/x.pdf?id=7"),
    ("https://example.org/x.pdf?apikey=T", "https://example.org/x.pdf"),
    ("https://example.org/x.pdf?api-key=T", "https://example.org/x.pdf"),
    ("https://example.org/x.pdf?ssoToken=T", "https://example.org/x.pdf"),
    ("https://example.org/x.pdf?casa_token=T", "https://example.org/x.pdf"),
    ("https://example.org/x.pdf?st=STTOKEN&e=EXP", "https://example.org/x.pdf"),
    ("https://example.org/x.pdf?otp=123456", "https://example.org/x.pdf"),
    ("https://example.org/x.pdf?sign=SIGN", "https://example.org/x.pdf"),
    ("https://example.org/x.pdf?signed=SIGN&exp=1", "https://example.org/x.pdf"),
    ("https://example.org/x.pdf?u=jdoe&p=hunter2&lang=en", "https://example.org/x.pdf?lang=en"),
    ("https://example.org/x.pdf?u=7", "https://example.org/x.pdf?u=7"),
    ("https://example.org/x.pdf?SessionID=1&ref=a", "https://example.org/x.pdf?ref=a"),
    ("https://example.org/x.pdf?id=AbCdEf0123456789AbCdEf01", "https://example.org/x.pdf"),
    ("https://example.org/x.pdf?id=abcdefghijklmnopqrstuvwxyz",
     "https://example.org/x.pdf?id=abcdefghijklmnopqrstuvwxyz"),
    ("https://example.org/x.pdf?id=7;user=jane", "https://example.org/x.pdf?id=7"),
    ("https://jane:secret@example.org/a.pdf", "https://example.org/a.pdf"),
    ("https://jane@example.org/a.pdf", "https://example.org/a.pdf"),
    ("HTTPS://jane:pw@Example.org:8443/x.pdf", "https://Example.org:8443/x.pdf"),
    ("https://a:b@c:d@example.org/x", "https://example.org/x"),
    ("http://[::1]:80@other.example.org/x", "http://other.example.org/x"),
    ("https://example.org\\@other.example.org/x.pdf", ""),                     # an @ in the path: no link
    ("https://example.org\\x.pdf?token=T", "https://example.org/x.pdf"),
    ("https://example.org/x;jsessionid=ABC/y.pdf", "https://example.org/x/y.pdf"),
    ("https://example.org/a;jsessionid=9F?id=7", "https://example.org/a?id=7"),
    ("10.1234/w.1", "https://doi.org/10.1234/w.1"),
    ("10.1234/abc?casa_token=SECRET", "https://doi.org/10.1234/abc"),
    ("doi:10.1234/abc#access_token=X", "https://doi.org/10.1234/abc"),
    ("DOI:10.1234/abc?ref=a", "https://doi.org/10.1234/abc?ref=a"),
    ("file:///srv/private/a.pdf", ""), ("/srv/a.pdf", ""), ("https://[bad", ""), ("mailto:jane@example.org", ""),
]


@pytest.mark.parametrize("given,kept", LINKS)
def test_a_link_keeps_nothing_private(given, kept):
    assert clean_url(given) == kept


def test_what_is_left_out_is_told():
    assert source_files.left_out("https://example.org/a?token=T", "https://example.org/a")
    assert source_files.left_out("https://example.org/a#x", "https://example.org/a")
    assert source_files.left_out("https://example.org/a?b=1&token=T", "https://example.org/a?b=1")
    assert not source_files.left_out("https://example.org/a?b=1", "https://example.org/a?b=1")
    assert not source_files.left_out("10.1234/w.1", "https://doi.org/10.1234/w.1")


# second review round: links that a re-download needs, and private ones that get no link at all
LINKS += [
    ("https://journals.example.org/article/file?id=10.1371/journal.pone.0123456&type=printable",
     "https://journals.example.org/article/file?id=10.1371/journal.pone.0123456&type=printable"),
    ("https://library.example.org/showCitFormats?doi=10.1111%2Fj.1540-6261.2011.01234.x",
     "https://library.example.org/showCitFormats?doi=10.1111%2Fj.1540-6261.2011.01234.x"),
    ("https://laws.example.org/section.xhtml?lawCode=PEN&sectionNum=187",
     "https://laws.example.org/section.xhtml?lawCode=PEN&sectionNum=187"),
    ("https://stats.example.org/data?countryCode=USA&year=2019",
     "https://stats.example.org/data?countryCode=USA&year=2019"),
    ("https://example.org/cb?auth_code=X&n=1", "https://example.org/cb?n=1"),
    ("https://example.org/x.pdf?access_code=7F3K9Q&n=1", "https://example.org/x.pdf?n=1"),     # any name ending in code
    ("https://example.org/x.pdf?accessCode=7F3K9Q&n=1", "https://example.org/x.pdf?n=1"),
    ("https://example.org/x.pdf?share_code=7F3K9Q&n=1", "https://example.org/x.pdf?n=1"),
    ("https://example.org/x.pdf?verification_code=123456&n=1", "https://example.org/x.pdf?n=1"),
    ("https://example.org/x.pdf?invite_code=ABCD12&n=1", "https://example.org/x.pdf?n=1"),
    ("https://example.org/x.pdf?Code=7F3K9Q&n=1", "https://example.org/x.pdf?n=1"),
    ("https://example.org/x.pdf?auth-code=7F3K9Q&n=1", "https://example.org/x.pdf?n=1"),
    ("https://example.org/x.pdf?zipCode=20742&n=1", "https://example.org/x.pdf?n=1"),
    ("https://example.org/x?languageCode=en&langCode=de&currencyCode=USD&sectionCode=3&jurisdictionCode=CA",
     "https://example.org/x?languageCode=en&langCode=de&currencyCode=USD&sectionCode=3&jurisdictionCode=CA"),
    ("https://example.org/x?LAWCODE=PEN&country_code=US", "https://example.org/x?LAWCODE=PEN&country_code=US"),
    ("https:\\\\example.org\\paper.pdf", "https://example.org/paper.pdf"),           # backslashes, no //
    ("https:\\\\drive.google.com\\file\\d\\abc", ""),
    ("https://drive.google.com./file/d/abc/view", ""), ("https://DRIVE.GOOGLE.COM/file/d/abc/view", ""),
    ("https://drive.google.com:443/file/d/abc/view", ""),
    ("https://drive.usercontent.google.com/download?id=1AbC&export=download", ""),
    ("https://contoso.box.com/v/vanityname", ""), ("https://contoso.box.com/file/1234567", ""),
    ("https://example.org/u/jane.roe%2540example.org/x.pdf", ""),
    ("https://example.org/u/jane.roe%252540example.org/x.pdf", ""),
    ("https://example.org/u/jane.roe%25252540example.org/x.pdf", ""),
    ("https://example.org/u/jane.roe%2525252540example.org/x.pdf", ""),               # an @ encoded five times
    ("https://example.org/x.pdf?r=jane.roe%2525252540example.org&n=1", "https://example.org/x.pdf?n=1"),
    ("https://example.org/u/jane.roe%" + "25" * 10 + "40example.org/x.pdf", ""),       # still encoded after 10 passes
    ("https://app.box.com/./s/abc123", ""), ("https://app.box.com/x/../s/abc123", ""),  # dot segments, as a server
    ("https://app.box.com/x/%2e%2e/s/abc123", ""), ("https://app.box.com/x/%252E%252E/s/abc123", ""),  # reads them
    ("https://app.box.com/s/../files/0/f/1", "https://app.box.com/s/../files/0/f/1"),
    ("https://example.org/x.pdf?ref=someone%2540example.org&n=1", "https://example.org/x.pdf?n=1"),
    ("https://drive%2Egoogle%2Ecom/file/d/abc", ""), ("https://app.box.com/%73/abc123", ""),
    ("https://app.box.com//s/abc123", ""), ("https://app.box.com/File/123456", ""),
    ("https://example.org/x.pdf?access_code2=A&n=1", "https://example.org/x.pdf?n=1"),
    ("https://example.org/x.pdf?accesscodes=A&n=1", "https://example.org/x.pdf?n=1"),
    ("https://example.org/x?countryCodes=US&lawCode2=PEN", "https://example.org/x?countryCodes=US&lawCode2=PEN"),
    ("https://example.org/cb?oauth_code=X&n=1", "https://example.org/cb?n=1"),
    ("https://example.org/item?id=123e4567-e89b-12d3-a456-426614174000", "https://example.org/item"),
    ("https://example.org/x.pdf?hmackey=1&n=1", "https://example.org/x.pdf?n=1"),        # names ending in key, sig
    ("https://example.org/x.pdf?urlsig=1&n=1", "https://example.org/x.pdf?n=1"),
    ("https://example.org/x.pdf?xauth=1&n=1", "https://example.org/x.pdf?n=1"),
    ("https://example.org/x.pdf?devpass=1&n=1", "https://example.org/x.pdf?n=1"),
    ("https://example.org/x.pdf?userpwd=1&n=1", "https://example.org/x.pdf?n=1"),
    ("https://example.org/x.pdf?mysession=1&n=1", "https://example.org/x.pdf?n=1"),
    ("https://example.org/x.pdf?wsid=1&n=1", "https://example.org/x.pdf?n=1"),
    ("https://example.org/people/jane.doe@example.org/cv.pdf", ""),
    ("https://example.org/people/jane.doe%40example.org/cv.pdf", ""),
    ("ftp://good.example.org\\x@other.example.org/a.pdf", ""),
    ("ftp://good.example.org\\pub\\a.pdf", "ftp://good.example.org/pub/a.pdf"),
    ("https://univ-my.sharepoint.com/:b:/g/personal/jdoe/EaBcDeFg?e=AbC123", ""),
    ("https://1drv.ms/b/s!AbCdEf", ""), ("https://onedrive.live.com/redir?resid=ABC", ""),
    ("https://dl.dropboxusercontent.com/s/abc/paper.pdf", ""), ("https://dropbox.com/s/abc/paper.pdf", ""),
    ("https://drive.google.com/uc?export=download&id=1AbC", ""), ("https://docs.google.com/document/d/1AbC/edit", ""),
    ("https://univ.app.box.com/s/abc123", ""), ("https://app.box.com/shared/static/abc123.pdf", ""),
    ("https://www.box.com/pricing", "https://www.box.com/pricing"),
    ("https://notdropbox.com.example.org/paper.pdf", "https://notdropbox.com.example.org/paper.pdf"),
]


@pytest.mark.parametrize("given", ["https://www.dropbox.com/s/abc/x.pdf", "https://example.org/a@b/x.pdf",
                                   "https://x.sharepoint.com/:b:/g/y"])
def test_a_private_link_is_told_from_one_that_isnt_a_link(given):
    assert clean_url(given) == "" and source_files.private_link(given)
    assert not source_files.private_link("file:///srv/a.pdf") and not source_files.private_link("https://example.org/a")


ERRORS = ["Just a moment...", "404 - Not Found", "Access denied | example.org", "Attention Required! | Cloudflare",
          "403 Forbidden", "Error 404 (Not Found)!!1", "503 Service Unavailable", "Too Many Requests",
          "Page not found - Example University Library", "Are you a robot?", "Error", "Redirecting...",
          "Request Rejected", "Security Check Required",
          "ShieldSquare Captcha", "Radware Bot Manager Captcha", "hCaptcha challenge page", "Bot Verification",
          "Human Verification", "Please verify you are human to continue to the site of an invented journal",
          "Are you a robot? An invented publisher checks your browser", "Access Denied",
          "Robot verification", "Verify You're Human",
          "Verify You\u2019re Human",
          "Verify you are not a robot", "Pardon Our Interruption"]        # a robot-check word: refused, --anyway
TITLES = ["Access Denied: The Politics of Exclusion", "Rural Hospitals: Service Unavailable in Forty Counties",
          "Not Found in the Archive: Lost Records of an Invented Town", "The Error of Our Ways", "500 Days of Widgets",
          "1984", "Widgets in Small Towns - 2019 Report",
          "The CAPTCHA as a Security Measure: A Review", "CAPTCHA: Using Hard AI Problems for Security",
          "The Human Verification Problem in Online Surveys", "Just a Moment: Time Use in Families"]
# a word that real titles use too (captcha, just a moment, human verification) is a robot check only in a short title


@pytest.mark.parametrize("title", ERRORS)
def test_an_error_title(title):
    assert source_files.error_title(title)


@pytest.mark.parametrize("title", TITLES)
def test_a_real_title_with_such_words_is_no_error(title):
    assert not source_files.error_title(title)


@pytest.mark.parametrize("title", ["ShieldSquare Captcha", "Radware Bot Manager Captcha", "hCaptcha challenge page"])
def test_a_robot_check_with_a_long_text_is_refused(tmp_path, title):
    text = "We have detected unusual activity from your network; complete the check below to continue. " * 12
    page = tmp_path / "page.html"
    page.write_text(f"<html><head><title>{title}</title></head><body><p>{text}</p></body></html>")
    assert "a robot check" in source_files.refusal(page, "html")
