"""
Fix foreign key definitions in all models.
Remove sa_column_kwargs with ondelete - not compatible with SQLite.
"""

import os
import re

models_dir = "/home/chandra/Documents/CAMS/app/models"

def fix_file(filepath):
    """Remove sa_column_kwargs lines with ondelete."""
    with open(filepath, 'r') as f:
        lines = f.readlines()
    
    new_lines = []
    skip_next = False
    changes = 0
    
    for i, line in enumerate(lines):
        # Skip lines with sa_column_kwargs containing ondelete
        if 'sa_column_kwargs' in line and 'ondelete' in line:
            changes += 1
            # Check if the previous line has the Field( opening
            if new_lines and 'Field(' in new_lines[-1] and new_lines[-1].rstrip().endswith(','):
                # Remove the trailing comma from previous line
                new_lines[-1] = new_lines[-1].rstrip().rstrip(',') + '\n'
            continue
        
        # Keep lines that have sa_column_kwargs but NOT ondelete (like nullable)
        new_lines.append(line)
    
    if changes > 0:
        with open(filepath, 'w') as f:
            f.writelines(new_lines)
    
    return changes

# Files to fix
model_files = [
    "organization.py",
    "student.py",
    "organization_role.py",
    "activity.py",
    "activity_session.py",
    "stamp_rule.py",
    "attendance_window.py",
    "attendance_check.py",
    "activity_registration.py",
    "registration_waitlist.py",
    "stamp.py",
    "certificate.py"
]

print("Fixing foreign key definitions in models...")
print("(Removing ondelete constraints for SQLite compatibility)\n")

total_changes = 0
for filename in model_files:
    filepath = os.path.join(models_dir, filename)
    if not os.path.exists(filepath):
        print(f"⚠ Skipping {filename} - file not found")
        continue
    
    changes = fix_file(filepath)
    total_changes += changes
    
    if changes == 0:
        print(f"✓ {filename} - no changes needed")
    else:
        print(f"✓ {filename} - removed {changes} ondelete constraint(s)")

print(f"\n✅ Fixed {total_changes} foreign key definitions!")
print("\nNote: SQLite doesn't enforce foreign key cascades during development.")
print("For production (PostgreSQL), we'll add proper CASCADE/RESTRICT via Alembic migrations.")
