"""Property identity across agencies: which listings publish the same unit (Issue #232).

``compare`` builds comparison vectors (with the hard rules learned from real false
positives), ``model`` scores them with Fellegi-Sunter weights learned from the owner's
decisions, and ``resolve`` clusters listings into Properties. See
docs/adr/0001-property-identity.md.
"""
