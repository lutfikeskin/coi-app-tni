"""Shared COI limit presets and GL field specifications."""

GL_LIMITS_OPTION_1M = "$1,000,000"
GL_LIMITS_OPTION_2M = "$2,000,000"
GL_LIMITS_OPTIONS = (GL_LIMITS_OPTION_1M, GL_LIMITS_OPTION_2M, "Custom")
GL_PRESET_AGGREGATE = {
    GL_LIMITS_OPTION_1M: "$1,000,000",
    GL_LIMITS_OPTION_2M: "$2,000,000",
}
GL_OCCURRENCE_PRESET = "$1,000,000"
GL_LIMITS_DEFAULT = GL_LIMITS_OPTION_2M
GL_FIRE_DEFAULT = "$100,000"
GL_MED_DEFAULT = "$5,000"
GL_CUSTOM_FIELD_SPECS = (
    ("occ", "gl_occurrence_limit", "Each Occurrence", GL_OCCURRENCE_PRESET),
    ("fire", "gl_fire_damage_limit", "Damage to Rented Premises", GL_FIRE_DEFAULT),
    ("med", "gl_med_exp_limit", "Med Exp", GL_MED_DEFAULT),
    ("personal", "gl_personal_adv_limit", "Personal & Adv Injury", GL_OCCURRENCE_PRESET),
    ("agg", "gl_general_aggregate", "General Aggregate", GL_PRESET_AGGREGATE[GL_LIMITS_OPTION_2M]),
    ("products", "gl_products_aggregate", "Products - Comp/OP Agg", GL_PRESET_AGGREGATE[GL_LIMITS_OPTION_2M]),
)

REEFER_LIMIT_DEFAULT = "$100,000"
REEFER_DED_DEFAULT = "$2,500"
CARGO_BOX_LABEL = "Motor Truck Cargo"
REEFER_BOX_SUFFIX = "With Reefer Breakdown"
REEFER_LIMIT_LABEL = "Reefer"
CARGO_LIMIT_LABEL = "Cargo"

