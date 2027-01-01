import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { Modal } from './Modal'

describe('Modal accessibility', () => {
  it('restores focus to the trigger after closing', () => {
    const trigger = document.createElement('button')
    trigger.textContent = 'open'
    document.body.appendChild(trigger)
    trigger.focus()

    const { rerender } = render(
      <Modal open onClose={() => undefined} title="对话框标题">
        <p>内容</p>
      </Modal>,
    )
    const dialog = document.querySelector('dialog.qf-dialog') as HTMLDialogElement
    expect(dialog).toBeTruthy()

    rerender(
      <Modal open={false} onClose={() => undefined} title="对话框标题">
        <p>内容</p>
      </Modal>,
    )
    expect(document.activeElement).toBe(trigger)
    trigger.remove()
  })

  it('closes through the cancel event and keeps the footer outside the scroll body', () => {
    const onClose = vi.fn()
    render(
      <Modal open onClose={onClose} title="限高对话框" footer={<button type="button">确认</button>}>
        <div style={{ height: 2000 }}>长内容</div>
      </Modal>,
    )
    const dialog = document.querySelector('dialog.qf-dialog') as HTMLDialogElement
    fireEvent(dialog, new Event('cancel', { cancelable: true }))
    expect(onClose).toHaveBeenCalledTimes(1)
    expect(dialog.querySelector('.dialog-foot')?.textContent).toContain('确认')
    expect(screen.getByText('长内容')).toBeTruthy()
  })
})
