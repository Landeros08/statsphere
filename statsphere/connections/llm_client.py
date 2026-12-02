import requests

from statsphere.config import settings


def list_models() -> list:
    response = requests.get(f"{settings.llm_base_url}/api/tags", timeout=10)
    response.raise_for_status()
    return [m["name"] for m in response.json().get("models", [])]


def server_version() -> str:
    response = requests.get(f"{settings.llm_base_url}/api/version", timeout=10)
    response.raise_for_status()
    return response.json().get("version", "unknown")


def model_available() -> bool:
    wanted = settings.llm_model
    names = list_models()
    return wanted in names or f"{wanted}:latest" in names


def chat(system_prompt: str, user_prompt: str, temperature: float = 0.2) -> str:
    payload = {
        "model": settings.llm_model,
        "stream": False,
        "options": {"temperature": temperature},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    response = requests.post(f"{settings.llm_base_url}/api/chat", json=payload, timeout=300)
    response.raise_for_status()
    return response.json()["message"]["content"].strip()
