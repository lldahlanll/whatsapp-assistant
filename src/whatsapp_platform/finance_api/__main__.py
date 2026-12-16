"""``python -m whatsapp_platform.finance_api``"""

import uvicorn

from whatsapp_platform.finance_api.app import create_app
from whatsapp_platform.finance_api.settings import load_settings
from whatsapp_platform.infrastructure.logging.setup import setup_logging

HOST = "0.0.0.0"  # noqa: S104 - port tidak dibuka di host; hanya container sejaringan yang bisa menjangkau
PORT = 8079


def main() -> None:
    settings = load_settings()
    setup_logging(app_env="production")
    # Log akses uvicorn memuat kata kunci pencarian, jadi diganti log milik aplikasi.
    uvicorn.run(create_app(settings), host=HOST, port=PORT, access_log=False, server_header=False)


if __name__ == "__main__":
    main()
