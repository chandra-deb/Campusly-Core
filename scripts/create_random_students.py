import asyncio
import argparse
import random
import string
import httpx
import sys

# Data for random generation
DEPARTMENTS = [
    "Computer Science", "Electrical Engineering", "Mechanical Engineering",
    "Civil Engineering", "Business Administration", "Economics",
    "Psychology", "Biology", "Chemistry", "Physics", "Mathematics",
    "English Literature", "History", "Political Science"
]

FIRST_NAMES = [
    "James", "Mary", "John", "Patricia", "Robert", "Jennifer", "Michael", "Linda",
    "William", "Elizabeth", "David", "Barbara", "Richard", "Susan", "Joseph", "Jessica",
    "Thomas", "Sarah", "Charles", "Karen", "Christopher", "Nancy", "Daniel", "Lisa",
    "Matthew", "Betty", "Anthony", "Margaret", "Mark", "Sandra"
]

LAST_NAMES = [
    "Smith", "Johnson", "Williams", "Brown", "Jones", "Garcia", "Miller", "Davis",
    "Rodriguez", "Martinez", "Hernandez", "Lopez", "Gonzalez", "Wilson", "Anderson",
    "Thomas", "Taylor", "Moore", "Jackson", "Martin", "Lee", "Perez", "Thompson",
    "White", "Harris", "Sanchez", "Clark", "Ramirez", "Lewis", "Robinson"
]

def generate_random_string(length=8):
    return ''.join(random.choices(string.ascii_lowercase + string.digits, k=length))

def generate_student_data():
    first_name = random.choice(FIRST_NAMES)
    last_name = random.choice(LAST_NAMES)
    name = f"{first_name} {last_name}"
    
    # Generate unique-ish email
    random_suffix = generate_random_string(4)
    email = f"{first_name.lower()}.{last_name.lower()}.{random_suffix}@university.edu"
    
    # Generate Student ID
    student_id = f"S{random.randint(20200000, 20259999)}"
    
    return {
        "email": email,
        "password": "password123",
        "name": name,
        "student_id": student_id,
        "department": random.choice(DEPARTMENTS),
        "year": random.randint(1, 4),
        "phone": f"+1{random.randint(2000000000, 9999999999)}"
    }

async def create_students(api_url, count):
    async with httpx.AsyncClient() as client:
        print(f"Creating {count} student accounts...")
        
        success_count = 0
        fail_count = 0
        
        for i in range(count):
            student_data = generate_student_data()
            
            try:
                response = await client.post(
                    f"{api_url}/auth/register",
                    json=student_data
                )
                
                if response.status_code == 201:
                    print(f"[{i+1}/{count}] ✅ Created: {student_data['name']} ({student_data['email']})")
                    success_count += 1
                else:
                    print(f"[{i+1}/{count}] ❌ Failed: {student_data['email']} - {response.text}")
                    fail_count += 1
                    
            except Exception as e:
                print(f"[{i+1}/{count}] ❌ Error: {e}")
                fail_count += 1
        
        print("\nSummary:")
        print(f"Total Requested: {count}")
        print(f"Successful: {success_count}")
        print(f"Failed: {fail_count}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Create random student accounts")
    parser.add_argument("--url", default="http://localhost:8000/api", help="API Base URL")
    parser.add_argument("--count", type=int, default=10, help="Number of students to create")
    
    args = parser.parse_args()
    
    asyncio.run(create_students(args.url, args.count))
