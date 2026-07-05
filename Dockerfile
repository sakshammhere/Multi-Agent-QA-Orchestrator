# Use the official Microsoft Playwright image which comes with Chromium and Python pre-installed
FROM mcr.microsoft.com/playwright/python:v1.44.0-jammy

# Set environment variables so Python output goes straight to terminal and we know it's Docker
ENV PYTHONUNBUFFERED=1
ENV DOCKER_ENV=1

# Set the working directory
WORKDIR /app

# Copy the requirements file and install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy the rest of the application code
COPY . .

# Expose port 7860 (This is the standard port Hugging Face Spaces expects)
EXPOSE 7860

# Command to run the FastAPI application
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "7860"]
