
import sys
import subprocess
from pathlib import Path

# Project root directory
BASE_DIR = Path(__file__).resolve().parent

# Change to the project directory
import os
os.chdir(BASE_DIR)


def main():
    print("=" * 50)
    print("          CAREERPATH.AI - APPLICATION STARTUP")
    print("=" * 50)

    # Check that the FastAPI application exists
    app_file = BASE_DIR / "app" / "main.py"

    if not app_file.exists():
        print("\nERROR: app/main.py was not found.")
        print("Make sure run.py is inside the careerpath.ai project folder.")
        sys.exit(1)

    # Check that the virtual environment's Python has required packages
    try:
        import fastapi
        import uvicorn
    except ImportError:
        print("\nRequired packages are missing.")
        print("Install them with:")
        print("    python -m pip install -r requirements.txt")
        sys.exit(1)

    print("\nStarting careerpath.ai...")
    print("Open your browser at: http://127.0.0.1:8000")
    print("Press CTRL+C to stop the application.")
    print("-" * 50)

    # Run the FastAPI application
    command = [
        sys.executable,
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        "127.0.0.1",
        "--port",
        "8000",
        "--reload",
    ]

    try:
        subprocess.run(command, cwd=BASE_DIR, check=False)
    except KeyboardInterrupt:
        print("\ncareerpath.ai stopped.")


if __name__ == "__main__":
    main()
