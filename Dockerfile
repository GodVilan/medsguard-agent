# Use a lightweight python image
FROM python:3.12-slim

# Set working directory inside the container
WORKDIR /app

# Install system dependencies if needed
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Copy package requirement manifests
COPY requirements.txt .

# Install python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy all codebase files into the container
COPY . .

# Expose the default Cloud Run port
EXPOSE 8080

# Environment variables defaults
ENV MEDSGUARD_ENV=production
ENV MEDSGUARD_ROLE=patient
ENV PORT=8080

# Run the FastAPI server
CMD ["python", "app.py"]
