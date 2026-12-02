"""Browser register projection after the complete native calculation.

The annual component witness belongs to the source model and is consumed by
the RDS comparison. The register page reads the calculated controls and the
original physical observations, never this additional engine-only witness.
Keep the source tree intact for subsequent cards, exports and source guards.
"""
from __future__ import annotations


def _engine_witness(key, value):
    return (key == 'reported_component_amounts' and isinstance(value, dict)
            and value.get('schema') == 'ks6-annual-source-components-v1'
            and value.get('basis') == 'labelled_annual_work_material_columns')


def project(register):
    """Omit only the typed engine witness; retain every other JSON location.

    Copy on change rather than mutating source observations or copying their
    large unchanged histories. Unknown schemas are preserved unchanged.
    """
    if isinstance(register, dict):
        result = None
        for key, value in register.items():
            if _engine_witness(key, value):
                if result is None:
                    result = dict(register)
                del result[key]
            else:
                projected = project(value)
                if projected is not value:
                    if result is None:
                        result = dict(register)
                    result[key] = projected
        return register if result is None else result
    if isinstance(register, list):
        result = None
        for index, value in enumerate(register):
            projected = project(value)
            if projected is not value:
                if result is None:
                    result = list(register)
                result[index] = projected
        return register if result is None else result
    return register
