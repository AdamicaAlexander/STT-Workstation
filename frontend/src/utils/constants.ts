export interface SelectOption {
  value: string
  label: string
}

export const COLAB_RUNTIMES: readonly SelectOption[] = [
  { value: 'CPU (Free)', label: 'CPU (Free)' },
  { value: 'GPU - T4 16GB VRAM (Free)', label: 'T4 16GB (Free)' },
  { value: 'GPU - L4 24GB VRAM (Pro)', label: 'L4 24GB (Pro)' },
  { value: 'GPU - A100 40GB VRAM (Pro)', label: 'A100 40GB (Pro)' },
  { value: 'GPU - A100 80GB VRAM (Pro)', label: 'A100 80GB (Pro)' },
  { value: 'GPU - G4 96GB VRAM (Pro+)', label: 'G4 96GB (Pro+)' },
  { value: 'GPU - H100 80GB VRAM (Pro+)', label: 'H100 80GB (Pro+)' },
] as const

export const DEFAULT_RUNTIME = 'GPU - T4 16GB VRAM (Free)'

export const WHISPER_MODELS: readonly SelectOption[] = [
  { value: 'large-v3-turbo', label: 'large-v3-turbo' },
  { value: 'large-v3', label: 'large-v3' },
  { value: 'medium', label: 'medium' },
  { value: 'small', label: 'small' },
  { value: 'base', label: 'base' },
  { value: 'tiny', label: 'tiny' },
] as const

export const DEFAULT_WHISPER_MODEL = 'large-v3-turbo'

export const EXPORT_FORMATS: readonly SelectOption[] = [
  { value: 'json', label: 'JSON (.json)' },
  { value: 'txt', label: 'Text (.txt)' },
] as const

export const SUPPORTED_AUDIO_ACCEPT =
  '.wav,.mp3,.flac,.m4a,.ogg,.aac,.opus,.webm'

export const LANGUAGES: readonly SelectOption[] = [
  { value: 'auto', label: 'Auto-detect' },
  { value: 'af', label: 'Afrikaans (af)' },
  { value: 'ar', label: 'Arabic (ar)' },
  { value: 'eu', label: 'Basque (eu)' },
  { value: 'bn', label: 'Bengali (bn)' },
  { value: 'bg', label: 'Bulgarian (bg)' },
  { value: 'ca', label: 'Catalan (ca)' },
  { value: 'zh', label: 'Chinese (zh)' },
  { value: 'hr', label: 'Croatian (hr)' },
  { value: 'cs', label: 'Czech (cs)' },
  { value: 'da', label: 'Danish (da)' },
  { value: 'nl', label: 'Dutch (nl)' },
  { value: 'en', label: 'English (en)' },
  { value: 'et', label: 'Estonian (et)' },
  { value: 'fi', label: 'Finnish (fi)' },
  { value: 'fr', label: 'French (fr)' },
  { value: 'gl', label: 'Galician (gl)' },
  { value: 'de', label: 'German (de)' },
  { value: 'el', label: 'Greek (el)' },
  { value: 'he', label: 'Hebrew (he)' },
  { value: 'hi', label: 'Hindi (hi)' },
  { value: 'hu', label: 'Hungarian (hu)' },
  { value: 'is', label: 'Icelandic (is)' },
  { value: 'id', label: 'Indonesian (id)' },
  { value: 'it', label: 'Italian (it)' },
  { value: 'ja', label: 'Japanese (ja)' },
  { value: 'ko', label: 'Korean (ko)' },
  { value: 'lv', label: 'Latvian (lv)' },
  { value: 'lt', label: 'Lithuanian (lt)' },
  { value: 'ms', label: 'Malay (ms)' },
  { value: 'no', label: 'Norwegian (no)' },
  { value: 'fa', label: 'Persian (fa)' },
  { value: 'pl', label: 'Polish (pl)' },
  { value: 'pt', label: 'Portuguese (pt)' },
  { value: 'ro', label: 'Romanian (ro)' },
  { value: 'ru', label: 'Russian (ru)' },
  { value: 'sr', label: 'Serbian (sr)' },
  { value: 'sk', label: 'Slovak (sk)' },
  { value: 'sl', label: 'Slovenian (sl)' },
  { value: 'es', label: 'Spanish (es)' },
  { value: 'sw', label: 'Swahili (sw)' },
  { value: 'sv', label: 'Swedish (sv)' },
  { value: 'tl', label: 'Tagalog (tl)' },
  { value: 'ta', label: 'Tamil (ta)' },
  { value: 'te', label: 'Telugu (te)' },
  { value: 'th', label: 'Thai (th)' },
  { value: 'tr', label: 'Turkish (tr)' },
  { value: 'uk', label: 'Ukrainian (uk)' },
  { value: 'ur', label: 'Urdu (ur)' },
  { value: 'vi', label: 'Vietnamese (vi)' },
] as const
