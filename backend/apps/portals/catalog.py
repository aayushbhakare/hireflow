PORTAL_CATALOG = (
    {
        "key": "naukri",
        "name": "Naukri",
        "website_url": "https://www.naukri.com",
        "allowed_domains": ("naukri.com",),
        "auth_method": "browser_session",
        "integration_status": "assisted_session_ready",
        "supports_custom_url": False,
        "capabilities": {
            "official_api": False,
            "session_management": True,
            "job_discovery": False,
            "direct_apply": False,
            "per_application_resume_selection": False,
            "requires_human_intervention": True,
        },
        "notes": (
            "Retains encrypted user-assisted browser session health checks only. "
            "No official public API and Terms of Service restrict automated crawling; use manual JD analysis for Naukri listings."
        ),
    },
    {
        "key": "wellfound",
        "name": "Wellfound",
        "website_url": "https://wellfound.com",
        "allowed_domains": ("wellfound.com",),
        "auth_method": "browser_session",
        "integration_status": "user_assisted_placeholder",
        "supports_custom_url": False,
        "capabilities": {
            "official_api": False,
            "session_management": True,
            "job_discovery": False,
            "direct_apply": False,
            "per_application_resume_selection": False,
            "requires_human_intervention": True,
        },
        "notes": (
            "Startup job platform with anti-bot checks and custom application questions. "
            "Placeholder configuration in Phase 4; connector automation is deferred until verified."
        ),
    },
    {
        "key": "instahyre",
        "name": "Instahyre",
        "website_url": "https://www.instahyre.com",
        "allowed_domains": ("instahyre.com",),
        "auth_method": "browser_session",
        "integration_status": "user_assisted_placeholder",
        "supports_custom_url": False,
        "capabilities": {
            "official_api": False,
            "session_management": True,
            "job_discovery": False,
            "direct_apply": False,
            "per_application_resume_selection": False,
            "requires_human_intervention": True,
        },
        "notes": (
            "Curated tech portal using session authentication and profile-level resumes. "
            "User-assisted session setup supported; discovery/apply connectors are not active in Phase 4."
        ),
    },
    {
        "key": "linkedin",
        "name": "LinkedIn",
        "website_url": "https://www.linkedin.com",
        "allowed_domains": ("linkedin.com",),
        "auth_method": "browser_session",
        "integration_status": "user_assisted_placeholder",
        "supports_custom_url": False,
        "capabilities": {
            "official_api": False,
            "session_management": True,
            "job_discovery": False,
            "direct_apply": False,
            "per_application_resume_selection": False,
            "requires_human_intervention": True,
        },
        "notes": (
            "No open consumer job-application API and strict automated-access/anti-bot controls. "
            "Maintained as a user-assisted configuration record only; CAPTCHA/MFA is never bypassed."
        ),
    },
    {
        "key": "indeed",
        "name": "Indeed",
        "website_url": "https://in.indeed.com",
        "allowed_domains": ("indeed.com",),
        "auth_method": "browser_session",
        "integration_status": "user_assisted_placeholder",
        "supports_custom_url": False,
        "capabilities": {
            "official_api": False,
            "session_management": True,
            "job_discovery": False,
            "direct_apply": False,
            "per_application_resume_selection": False,
            "requires_human_intervention": True,
        },
        "notes": (
            "Protected by anti-bot verification and frequent external ATS redirects. "
            "Configured as an honest placeholder with portal-specific resume preferences."
        ),
    },
    {
        "key": "company_portal",
        "name": "Company Career Portals",
        "website_url": "",
        "allowed_domains": (),
        "auth_method": "external_portal",
        "integration_status": "assisted_session_ready",
        "supports_custom_url": True,
        "capabilities": {
            "official_api": True,
            "session_management": True,
            "job_discovery": True,
            "direct_apply": False,
            "per_application_resume_selection": False,
            "requires_human_intervention": False,
        },
        "notes": (
            "Company career portals and ATS boards. Automated discovery supports public Greenhouse/Lever APIs "
            "and public HTTPS career pages exposing schema.org JobPosting JSON-LD."
        ),
    },
)

PORTAL_MAP = {entry["key"]: entry for entry in PORTAL_CATALOG}
PORTAL_CHOICES = [(entry["key"], entry["name"]) for entry in PORTAL_CATALOG]
