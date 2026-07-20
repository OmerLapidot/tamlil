export interface Segment {
  id: string
  start: number
  end: number
  speaker: string
  text: string
  confidence: number
}

export interface Transcript {
  version: number
  speakers: Record<string, string>
  segments: Segment[]
}

export interface RecordingMeta {
  id: string
  title: string
  durationSec: number
  audioUrl: string
  status?: 'processing' | 'ready' | 'failed'
  error?: string
}
