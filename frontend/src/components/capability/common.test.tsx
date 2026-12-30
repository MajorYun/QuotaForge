import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import { ReviewStateBadge, SignatureBadge, StateBadge, UnavailableAction } from './common'
import { ExpertForm, emptyExpertForm } from './ExpertForm'
import type { ExpertCategory, ExpertToolKey } from '../../lib/types'

describe('ReviewStateBadge', () => {
  it.each([
    ['trusted_builtin', '内置可信'],
    ['reviewed', '已审核'],
    ['pending', '待审核'],
    ['disabled', '已禁用'],
    ['risk', '风险发现'],
    ['unknown', '来源未知'],
  ])('renders %s as %s', (state, label) => {
    render(<ReviewStateBadge state={state} />)
    expect(screen.getByText(label)).toBeInTheDocument()
    expect(screen.getByText(label).textContent).not.toContain('安全')
  })

  it('falls back to the raw state for unknown values', () => {
    render(<ReviewStateBadge state="suspended" />)
    expect(screen.getByText('suspended')).toBeInTheDocument()
  })
})

describe('SignatureBadge', () => {
  it('shows 未核验 unless the signature is verified', () => {
    const { rerender } = render(<SignatureBadge state="unknown" />)
    expect(screen.getByText('未核验')).toBeInTheDocument()
    rerender(<SignatureBadge state="verified" />)
    expect(screen.getByText('签名已核验')).toBeInTheDocument()
  })
})

describe('UnavailableAction', () => {
  it('is a non-interactive aria-disabled chip exposing the backend note', () => {
    render(<UnavailableAction label="安装" note="POST /api/skills/{key}/install 未实现" />)
    const chip = screen.getByText('安装').closest('[aria-disabled="true"]')
    expect(chip).not.toBeNull()
    expect(chip?.getAttribute('title')).toContain('未实现')
    expect(chip?.tagName).not.toBe('BUTTON')
  })

  it('accepts both icon components and icon elements', () => {
    const { container } = render(
      <>
        <UnavailableAction label="甲" />
        <UnavailableAction label="乙" icon={<svg data-testid="custom-icon" />} />
      </>,
    )
    expect(container.querySelectorAll('svg').length).toBeGreaterThanOrEqual(2)
    expect(screen.getByTestId('custom-icon')).toBeInTheDocument()
  })
})

describe('StateBadge', () => {
  it('applies tone-based badge classes', () => {
    render(<StateBadge tone="danger">风险</StateBadge>)
    expect(screen.getByText('风险').className).toContain('badge-danger')
  })
})

describe('ExpertForm', () => {
  const categories: ExpertCategory[] = [
    { key: 'product', label: '产品', description: '', templates: ['pm'], has_template: true, note: '' },
    { key: 'art', label: '美术', description: '', templates: [], has_template: false, note: '暂无内置模板' },
  ]
  const tools: ExpertToolKey[] = [
    { key: 'read_code', label: '读取代码', description: '读取仓库文件' },
    { key: 'run_commands', label: '执行命令', description: '受守卫命令' },
  ]

  it('flags an empty name with aria-invalid and an alert', () => {
    render(<ExpertForm values={emptyExpertForm()} onChange={() => undefined} categories={categories} toolKeys={tools} />)
    const input = screen.getByLabelText(/名称/)
    expect(input).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByRole('alert').textContent).toContain('名称')
  })

  it('renders category options including template-less categories honestly', () => {
    render(<ExpertForm values={emptyExpertForm()} onChange={() => undefined} categories={categories} toolKeys={tools} />)
    expect(screen.getByRole('option', { name: '美术（无内置模板）' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: '产品' })).toBeInTheDocument()
  })

  it('renders tool permission checkboxes and numeric constraints', () => {
    render(<ExpertForm values={emptyExpertForm()} onChange={() => undefined} categories={categories} toolKeys={tools} />)
    expect(screen.getByLabelText(/读取代码/)).toBeInTheDocument()
    const concurrency = screen.getByLabelText(/最大并发/)
    expect(concurrency).toHaveAttribute('min', '1')
    expect(concurrency).toHaveAttribute('max', '16')
    expect(screen.getByRole('button', { name: '添加' })).toBeDisabled()
  })

  it('keeps custom tool names (mcp: / skill: references) visible as removable chips', () => {
    render(
      <ExpertForm
        values={{ ...emptyExpertForm(), allowed_tools: ['read_code', 'mcp:e2e:scan*', 'skill:impeccable'] }}
        onChange={() => undefined}
        categories={categories}
        toolKeys={tools}
      />,
    )
    expect(screen.getByRole('button', { name: /mcp:e2e:scan\*/ })).toHaveAttribute('title', '点击移除')
    expect(screen.getByRole('button', { name: /skill:impeccable/ })).toBeInTheDocument()
    // the built-in tool rendered as a checkbox is not duplicated as a chip
    expect(screen.queryByRole('button', { name: /^read_code/ })).toBeNull()
  })
})
