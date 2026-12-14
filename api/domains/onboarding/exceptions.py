class TrialSignupCreditRequired(ValueError):
    """Self-signup cannot be enabled without a positive trial credit."""


class TrialSignupTierRequired(ValueError):
    """Self-signup cannot be enabled without a signup Tier."""

    def __init__(self) -> None:
        super().__init__(
            "Offer Free with Agent Barn Telegram configured, or a purchasable paid tier, before enabling self-signup."
        )


class SignupAllowlistRequired(ValueError):
    """Allowing only listed domains with none listed would turn every sign-up away."""

    def __init__(self) -> None:
        super().__init__("Add at least one allowed domain first.")
