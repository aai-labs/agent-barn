from fastapi import FastAPI

from api.internal_app import create_internal_app

app: FastAPI = create_internal_app()
