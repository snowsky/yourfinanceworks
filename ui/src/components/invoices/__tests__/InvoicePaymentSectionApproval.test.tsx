import { describe, it, expect } from 'vitest'
import { useForm } from 'react-hook-form'
import { render, screen, fireEvent } from '@/test/test-utils'
import { Form } from '@/components/ui/form'
import en from '@/i18n/locales/en.json'
import { InvoicePaymentSection } from '@/components/invoices/InvoicePaymentSection'

const policy = { require_approval_before_send: true, approval_threshold_amount: 1000 }

function Harness({ savedStatus, price, savedPaid = 0, total = price }: { savedStatus: string; price: number; savedPaid?: number; total?: number }) {
  const form = useForm<any>({
    defaultValues: {
      status: savedStatus,
      paidAmount: savedPaid,
      currency: 'USD',
      items: [{ description: 'Work', quantity: 1, price }],
    },
  })
  return (
    <Form {...form}>
      <InvoicePaymentSection
        form={form}
        canEditPayment
        total={total}
        savedPaid={savedPaid}
        savedStatus={savedStatus}
        approvalSettings={policy}
      />
    </Form>
  )
}

const openStatusList = () =>
  fireEvent.keyDown(screen.getByRole('combobox'), { key: 'ArrowDown' })

const WARNING = /needs approval before it can take payments/

const isDisabled = (status: string) =>
  screen.getByRole('option', { name: en.invoices.status[status as keyof typeof en.invoices.status] })
    .getAttribute('aria-disabled') === 'true'

describe('InvoicePaymentSection approval rule', () => {
  it('warns and disables the statuses that need approval first', () => {
    render(<Harness savedStatus="draft" price={5475} />)
    expect(screen.getByText(WARNING)).toBeInTheDocument()

    openStatusList()

    for (const status of ['pending', 'partially_paid', 'paid', 'overdue']) {
      expect(isDisabled(status)).toBe(true)
    }
    expect(isDisabled('draft')).toBe(false)
    expect(isDisabled('cancelled')).toBe(false)
  })

  it('leaves every status available below the threshold', () => {
    render(<Harness savedStatus="draft" price={999} />)
    expect(screen.queryByText(WARNING)).toBeNull()

    openStatusList()

    expect(isDisabled('paid')).toBe(false)
  })

  it('leaves every status available once approved', () => {
    render(<Harness savedStatus="approved" price={5475} />)
    expect(screen.queryByText(WARNING)).toBeNull()
  })
})

describe('InvoicePaymentSection paid amount', () => {
  const NOTE = en.invoices.payment_update_note

  it('gives up focus on mouse wheel so scrolling cannot change the value', () => {
    render(<Harness savedStatus="approved" price={5475} />)
    const input = screen.getByRole('spinbutton')
    input.focus()

    fireEvent.wheel(input, { deltaY: -100 })

    expect(input).not.toHaveFocus()
  })

  it('says the invoice is approved only when it is', () => {
    const { unmount } = render(<Harness savedStatus="approved" price={5475} />)
    expect(screen.getByText(NOTE)).toBeInTheDocument()
    unmount()

    render(<Harness savedStatus="draft" price={5475} />)
    expect(screen.queryByText(NOTE)).toBeNull()
  })
})

describe('InvoicePaymentSection status and amount', () => {
  const pick = (status: keyof typeof en.invoices.status) => {
    openStatusList()
    fireEvent.click(screen.getByRole('option', { name: en.invoices.status[status] }))
  }
  const paid = () => screen.getByRole('spinbutton') as HTMLInputElement
  const type = (value: string) => fireEvent.change(paid(), { target: { value } })
  const status = () => screen.getByRole('combobox').textContent

  it('keeps recorded payments when an invoice is marked overdue', () => {
    render(<Harness savedStatus="partially_paid" price={100} savedPaid={40} />)
    pick('overdue')

    expect(paid()).toHaveValue(40)
    expect(screen.queryByText(/Saving will remove/)).toBeNull()
  })

  it('fills in the discounted total for Paid, and takes it back when another status is picked', () => {
    render(<Harness savedStatus="pending" price={500} total={400} />)
    pick('paid')
    expect(paid()).toHaveValue(400)
    expect(screen.getByText(/Saving will record a payment of .*400\.00/)).toBeInTheDocument()

    pick('overdue')
    expect(paid()).toHaveValue(null)
  })

  it('moves the status along with the amount typed', () => {
    render(<Harness savedStatus="overdue" price={100} />)
    type('45')
    expect(status()).toBe('Partially Paid')
    type('100')
    expect(status()).toBe('Paid')
    type('')
    expect(paid()).toHaveValue(null)
    expect(status()).toBe('Overdue')
  })

  it('shows an overpayment as one, not as settled', () => {
    render(<Harness savedStatus="pending" price={100} />)
    type('250')

    expect(screen.getByText('Overpaid by')).toBeInTheDocument()
    expect(screen.getByText(/150\.00/, { selector: 'dd' }).className).toContain('text-warning')
  })

  it('shows a status that was set elsewhere', () => {
    render(<Harness savedStatus="sent" price={100} />)
    expect(status()).toBe('Sent')
  })

  it('offers Draft once the recorded amount is cleared, and keeps it cleared', () => {
    render(<Harness savedStatus="paid" price={100} savedPaid={100} />)
    type('')
    expect(status()).toBe('Status from before the payment')
    fireEvent.blur(paid())

    pick('draft')
    expect(status()).toBe('Draft')
    expect(paid()).toHaveValue(null)
  })

  it('does not offer Draft or Pending while payments are recorded', () => {
    render(<Harness savedStatus="partially_paid" price={100} savedPaid={40} />)
    openStatusList()

    expect(isDisabled('draft')).toBe(true)
    expect(isDisabled('pending')).toBe(true)
    expect(isDisabled('overdue')).toBe(false)
  })
})
