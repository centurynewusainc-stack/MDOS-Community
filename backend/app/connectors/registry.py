from app.connectors.microsoft_graph import MicrosoftGraphConnector


_MICROSOFT = MicrosoftGraphConnector()


def get_connector(provider: str):
    if provider == _MICROSOFT.provider:
        return _MICROSOFT
    raise KeyError(provider)


def provider_catalog() -> list[dict]:
    return [
        {
            "provider": "microsoft_graph",
            "name": "OneDrive / SharePoint",
            "status": "available" if _MICROSOFT.configured else "needs_configuration",
            "auth_type": "oauth2",
            "supports_incremental_sync": True,
        },
        {
            "provider": "google_drive",
            "name": "Google Drive",
            "status": "planned",
            "auth_type": "oauth2",
            "supports_incremental_sync": False,
        },
        {
            "provider": "dropbox",
            "name": "Dropbox",
            "status": "planned",
            "auth_type": "oauth2",
            "supports_incremental_sync": False,
        },
        {
            "provider": "box",
            "name": "Box",
            "status": "planned",
            "auth_type": "oauth2",
            "supports_incremental_sync": False,
        },
    ]
