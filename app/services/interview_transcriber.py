from pathlib import Path
import os
from app.config import GROQ_API_KEY, GROQ_TIMEOUT_SECONDS, GROQ_MAX_RETRIES

TRANSCRIPTION_MODEL = 'whisper-large-v3-turbo'

def transcribe_audio(storage_path: str, translate_to_english: bool | None = None) -> str:
    """Transcribe audio; optionally translate multilingual speech to English.

    Groq Whisper supports multilingual transcription and a dedicated translation
    endpoint. Translation is opt-in via argument or GROQ_TRANSLATE_TO_ENGLISH.
    """
    if not GROQ_API_KEY:
        raise RuntimeError('Groq API key is not configured.')
    path=Path(storage_path)
    if not path.is_file(): raise FileNotFoundError('Interview recording was not found.')
    if path.stat().st_size==0: raise ValueError('Interview recording is empty.')
    from groq import Groq
    client=Groq(api_key=GROQ_API_KEY, timeout=GROQ_TIMEOUT_SECONDS, max_retries=GROQ_MAX_RETRIES)
    if translate_to_english is None:
        translate_to_english=os.getenv('GROQ_TRANSLATE_TO_ENGLISH','false').strip().lower() in {'1','true','yes','on'}
    with path.open('rb') as audio_file:
        payload={'file':(path.name,audio_file),'model':TRANSCRIPTION_MODEL,'response_format':'json'}
        result=(client.audio.translations.create(**payload) if translate_to_english else client.audio.transcriptions.create(**payload))
    transcript=(getattr(result,'text','') or '').strip()
    if not transcript: raise ValueError('No speech could be transcribed.')
    return transcript
