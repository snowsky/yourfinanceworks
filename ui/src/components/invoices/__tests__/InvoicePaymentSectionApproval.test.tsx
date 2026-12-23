import { describe, it, expect } from 'vitest'
import { useForm } from 'react-hook-form'
import { render, screen, fireEvent } from '@/test/test-utils'
import { Form } from '@/components/ui/form'
import en from '@/i18n/locales/en.json'
import { InvoicePaymentSection } from '@/components/invoices/InvoicePaymentSection'

const policy = { require_approval_before_send: true, approval_threshold_amount: 1000 }

function Harness({ savedStatus, price }: { savedStatus: string; price: number }) {
  const form = useForm<any>({
    defaultValues: {
      status: savedStatus,
      paidAmount: 0,
      currency: 'USD',
      items: [{ description: 'Work', quantity: 1, price }],
    },
  })
  return (
    <Form {...form}>
      <InvoicePaymentSection
        form={form}
        canEditPayment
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
