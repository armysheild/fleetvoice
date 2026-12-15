from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    database_url: str = "sqlite+aiosqlite:///./fleetvoice.db"
    redis_url: str = "redis://localhost:6379/0"
    public_base_url: str = "http://localhost:8000"
    cors_allowed_origins: str = "http://localhost:3000"

    plivo_auth_id: str = ""
    plivo_auth_token: str = ""
    plivo_api_base: str = "https://api.plivo.com/v1"

    sarvam_api_key: str = ""
    sarvam_stt_ws_url: str = "wss://api.sarvam.ai/speech-to-text-realtime/ws"
    sarvam_tts_ws_url: str = "wss://api.sarvam.ai/text-to-speech/ws?model=bulbul:v4-flash"
    sarvam_chat_api_url: str = "https://api.sarvam.ai/v2/chat/completions"
    sarvam_conversation_model: str = "sarvam-105b-conversations"
    sarvam_extraction_model: str = "sarvam-105b-conversations"


    razorpay_key_id: str = ""
    razorpay_key_secret: str = ""
    razorpay_webhook_secret: str = ""

    whatsapp_access_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_app_secret: str = ""
    whatsapp_verify_token: str = ""
    whatsapp_template_name: str = "fleetvoice_feedback_request"
    whatsapp_template_language: str = "en"
    whatsapp_graph_api_version: str = "v21.0"
    whatsapp_response_timeout_minutes: int = 120

    jwt_secret: str = ""
    media_signing_secret: str = ""

    s3_endpoint_url: str = ""  # empty => local disk storage
    s3_public_endpoint_url: str = ""  # browser-visible endpoint used only for presigning
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_bucket: str = "fleetvoice-recordings"
    s3_region: str = "us-east-1"
    local_storage_dir: str = "./data/recordings"

    # Keep vendor enforcement inside the one-minute billing boundary; Plivo
    # timeout execution/reporting can overshoot a cap set exactly at 60.
    call_time_limit_seconds: int = 58
    trai_window_start_hour: int = 9   # 09:00 IST
    trai_window_end_hour: int = 21    # 21:00 IST
    post_arrival_delay_minutes: int = 45
    retry_delay_hours: int = 2
    max_attempts: int = 2
    min_connected_seconds_for_review: int = 8
    active_call_timeout_seconds: int = 600
    quota_reservation_seconds: int = 60  # 58s cap rounded up to India 30/30 pulse

    environment: str = "development"


settings = Settings()
