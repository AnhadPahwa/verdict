from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
import json

def error(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": message})

def reject_constant(name):
    raise ValueError(f"{name} is not valid JSON")

app = FastAPI()

@app.post("/decide")
async def decide(request: Request):
    content_type = request.headers.get("content-type", "")
    media_type = content_type.split(';')[0].strip().lower()
    if media_type != "application/json":
        return error(415, "content-type must be application/json")
    body = await request.body()
    try:
        data = json.loads(body, parse_constant=reject_constant)
    except ValueError:
        return error(400, "body is not valid JSON")
    return {"ok": True}
