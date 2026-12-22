"""Public display settings needed before a user signs in."""

from fastapi import APIRouter, Response

from cloud_agent.api.errors import typed_error
from cloud_agent.deployment.site_content import site_content
from cloud_agent.settings import text_setting

router = APIRouter(prefix="/v1/agent")


@router.get("/site-config")
async def site_config(response: Response) -> dict[str, object]:
    """Return only the allowlisted site identity and the deployment's public site content."""
    response.headers["Cache-Control"] = "no-store"
    content = site_content()
    return {
        "branding": {
            "appName": text_setting("site.app_name"),
            "orgName": text_setting("site.org_name"),
            "orgUrl": text_setting("site.org_url"),
            "statusUrl": text_setting("site.status_url"),
            "docsUrl": text_setting("site.docs_url"),
            "contactUrl": text_setting("site.contact_url"),
        },
        "content": {
            "sourceUrl": content.source_url,
            "team": [member.public() for member in content.team],
        },
    }


@router.get("/site-config/photos/{digest}", response_class=Response)
async def site_photo(digest: str) -> Response:
    """Return one photo the deployment's public site content carries inline.

    The address is made from the content, so browsers keep the answer and never ask again.
    """
    photo = site_content().inline_photo(digest)
    if photo is None:
        raise typed_error(404, "not_found", "No such photo.", **{"Cache-Control": "no-store"})
    return Response(
        photo.data,
        media_type=photo.media_type,
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
            # An image is shown, never run: nothing it names may load.
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )
