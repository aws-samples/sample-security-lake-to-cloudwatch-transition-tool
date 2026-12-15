"""Apply the generated CloudWatch configuration from the delegated administrator account.

Discovery, planning and generation never change anything in AWS. This package is the
only code that does, and only when the user passes ``--apply``.
"""
