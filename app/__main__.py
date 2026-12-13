"""允许通过 `python -m app` 直接启动本地开发服务。"""

from app import create_app

app = create_app()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
