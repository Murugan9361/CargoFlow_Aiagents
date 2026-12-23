"""The one public address of the ad agent: the picture Instagram fetches while it publishes a post.

It serves only a picture that was staged for a real post, under a name nobody can guess, for a few minutes.
The gateway passes this path through without a login (Instagram has none); everything else stays behind the login.
"""
from fastapi import APIRouter, HTTPException, Response

from app.social import instagram_publish

router = APIRouter()


@router.api_route("/public/instagram/{name}.jpg", methods=["GET", "HEAD"], include_in_schema=False)
def instagram_picture(name: str) -> Response:
    jpeg = instagram_publish.fetch(name)
    if jpeg is None:
        raise HTTPException(404)
    return Response(jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
