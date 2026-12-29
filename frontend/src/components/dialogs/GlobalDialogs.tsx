import { useAppState } from '../../lib/store'
import { ProjectDialog } from './ProjectDialog'
import { TeamDialog } from './TeamDialog'
import { GlobalTaskDialog } from './GlobalTaskDialog'

export function GlobalDialogs() {
  const { globalDialog, openGlobalDialog } = useAppState()
  return (
    <>
      <ProjectDialog open={globalDialog === 'new-project'} onClose={() => openGlobalDialog(null)} />
      <TeamDialog open={globalDialog === 'new-team'} onClose={() => openGlobalDialog(null)} />
      <GlobalTaskDialog open={globalDialog === 'new-task'} onClose={() => openGlobalDialog(null)} />
    </>
  )
}
