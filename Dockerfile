FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY . .
# The checked-in flavor_embedder.pkl contains a UMAP reducer.
# Install the optional flavor dependencies and fail the image build if it cannot load.
RUN pip install --upgrade pip && pip install ".[flavor]" \
    && python -c "from bottleuniverse.flavor.embedder import FlavorEmbedder; m = FlavorEmbedder.load('/app/flavor_embedder.pkl'); assert m.is_fitted, 'Flavor model is not fitted'; print('Flavor model loaded:', m.info)"

EXPOSE 8000

COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

ENTRYPOINT ["/entrypoint.sh"]
