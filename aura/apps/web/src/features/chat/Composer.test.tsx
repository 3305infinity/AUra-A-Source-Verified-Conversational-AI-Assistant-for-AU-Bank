import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { stringsFor } from '@/lib/i18n'

import { Composer } from './Composer'

const strings = stringsFor('en')

function setup(overrides: Partial<Parameters<typeof Composer>[0]> = {}) {
  const onSend = vi.fn()
  const onCancel = vi.fn()
  render(
    <Composer
      onSend={onSend}
      onCancel={onCancel}
      isSending={false}
      strings={strings}
      {...overrides}
    />,
  )
  return { onSend, onCancel }
}

describe('Composer', () => {
  it('submits a typed question', async () => {
    const user = userEvent.setup()
    const { onSend } = setup()

    await user.type(screen.getByRole('textbox'), 'What is the annual debit card fee?')
    await user.click(screen.getByRole('button', { name: 'Send' }))

    expect(onSend).toHaveBeenCalledWith('What is the annual debit card fee?')
  })

  it('sends on Enter and inserts a newline on Shift+Enter', async () => {
    const user = userEvent.setup()
    const { onSend } = setup()
    const input = screen.getByRole('textbox')

    await user.type(input, 'First line')
    await user.keyboard('{Shift>}{Enter}{/Shift}')
    await user.type(input, 'Second line')
    expect(onSend).not.toHaveBeenCalled()

    await user.keyboard('{Enter}')
    expect(onSend).toHaveBeenCalledWith('First line\nSecond line')
  })

  it('clears the input after sending', async () => {
    const user = userEvent.setup()
    setup()

    await user.type(screen.getByRole('textbox'), 'A question{Enter}')

    expect(screen.getByRole('textbox')).toHaveValue('')
  })

  it('refuses to send whitespace only', async () => {
    const user = userEvent.setup()
    const { onSend } = setup()

    await user.type(screen.getByRole('textbox'), '    {Enter}')

    expect(onSend).not.toHaveBeenCalled()
  })

  it('trims surrounding whitespace', async () => {
    const user = userEvent.setup()
    const { onSend } = setup()

    await user.type(screen.getByRole('textbox'), '  padded question  {Enter}')

    expect(onSend).toHaveBeenCalledWith('padded question')
  })

  it('disables the send button while empty', () => {
    setup()
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
  })

  describe('while a request is in flight', () => {
    it('offers Stop instead of Send', () => {
      setup({ isSending: true })

      expect(screen.getByRole('button', { name: 'Stop' })).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'Send' })).not.toBeInTheDocument()
    })

    it('cancels when Stop is pressed', async () => {
      const user = userEvent.setup()
      const { onCancel } = setup({ isSending: true })

      await user.click(screen.getByRole('button', { name: 'Stop' }))

      expect(onCancel).toHaveBeenCalled()
    })

    it('does not send a second question on Enter', async () => {
      const user = userEvent.setup()
      const { onSend } = setup({ isSending: true })

      await user.type(screen.getByRole('textbox'), 'Another question{Enter}')

      expect(onSend).not.toHaveBeenCalled()
    })
  })

  describe('length limit', () => {
    // The backend caps `question` at 512 characters. Catching it here avoids a
    // round trip that can only end in a 422.
    it('blocks sending past the backend limit', async () => {
      const user = userEvent.setup()
      const { onSend } = setup()

      await user.click(screen.getByRole('textbox'))
      await user.paste('x'.repeat(513))
      await user.keyboard('{Enter}')

      expect(onSend).not.toHaveBeenCalled()
      expect(screen.getByRole('textbox')).toBeInvalid()
    })

    it('shows a counter only as the limit approaches', async () => {
      const user = userEvent.setup()
      setup()

      expect(screen.queryByText('64')).not.toBeInTheDocument()

      await user.click(screen.getByRole('textbox'))
      await user.paste('x'.repeat(460))

      expect(screen.getByText('52')).toBeInTheDocument()
    })
  })
})
