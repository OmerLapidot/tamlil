import { useState } from 'react'
import { EditorScreen } from './components/EditorScreen'
import { RecordingList } from './components/RecordingList'
import type { RecordingMeta } from './types'

export default function App() {
  const [selected, setSelected] = useState<RecordingMeta | null>(null)
  return (
    <div className="app">
      {selected
        ? <EditorScreen recording={selected} onBack={() => setSelected(null)} />
        : <RecordingList onOpen={setSelected} />}
    </div>
  )
}
