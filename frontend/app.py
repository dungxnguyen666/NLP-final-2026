"""Start FastAPI and serve the built React workspace."""

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("backend.api:app", host="127.0.0.1", port=8000)
