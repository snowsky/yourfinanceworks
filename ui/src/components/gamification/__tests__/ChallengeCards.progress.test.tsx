import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { ChallengeCards } from '../ChallengeCards';

const joined = {
  id: 1,
  challenge_id: 1,
  progress: 10,
  opted_in: true,
  is_completed: false,
  milestones: [],
  challenge: { id: 1, name: 'Invoice Master', description: 'd', challenge_type: 'personal', duration_days: 30, reward_xp: 200, requirements: [] },
};

describe('ChallengeCards progress', () => {
  it('shows the stored percentage as it is', () => {
    render(<ChallengeCards challenges={[joined as never]} />);

    expect(screen.getByText('10%')).toBeInTheDocument();
  });
});
