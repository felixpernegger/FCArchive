module

public import FormalConjecturesUtil

/-! Positive control for the fixture route: solution to `FCArchiveTest.Fixtures.AnswerFixed`. -/

@[expose] public section

namespace Fixture

def fixed_q.answer : ℕ := 4

theorem fixed_q : 2 + 2 = fixed_q.answer := rfl

end Fixture
