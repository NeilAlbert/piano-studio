"""Load the demo studio content (same as the PHP site's seed.sql). Safe to run more than once."""

from datetime import time
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from accounts.models import User
from catalog.models import LessonType, Package, Program
from content.models import FAQ, SiteSettings, Testimonial
from scheduling.models import AvailabilityRule, Weekday

SETTINGS = {
    "currency_code": "GHS",
    "currency_symbol": "GH₵",
    "cancellation_policy_hours": 24,
    "booking_horizon_days": 60,
    "max_series_weeks": 16,
    "contact_email": "hello@pianostudio.example",
    "contact_phone": "+233 55 000 0000",
    "address": "Osu, Accra, Ghana",
    "hours": "Mon–Fri 9:00–18:00 · Sat 9:00–13:00",
    "instagram_url": "https://instagram.com/",
    "youtube_url": "https://youtube.com/",
    "whatsapp_number": "+233550000000",
    "instructor_name": "Ama Mensah",
    "instructor_title": "Founder & Lead Instructor",
    "instructor_location": "Accra, Ghana",
    "tagline": "Patient, structured piano lessons for every age and level.",
    "bio": (
        "I am a classically trained pianist and educator with over 12 years of teaching experience in Accra. "
        "I hold a Licentiate diploma (LRSM) and a degree in Music Education, and I have guided hundreds of students "
        "from their very first scale to ABRSM and Trinity grade examinations. My lessons blend solid technique with "
        "music students genuinely love to play."
    ),
    "philosophy": (
        "Every student can make music. Progress comes from small, consistent steps, honest encouragement, "
        "and repertoire that speaks to the person at the bench."
    ),
    "approach": (
        "Lessons are structured around technique, reading, and repertoire, with theory woven in naturally. "
        "Beginners play real music in week one; advanced students deepen interpretation and exam technique."
    ),
    "credentials": "LRSM (Piano Performance)\nBA Music Education\nABRSM & Trinity exam centre experience\n12+ years teaching",
    "experience": (
        "12 years private studio teaching\n4 years music department teaching\n"
        "Founder of the studio's annual student recital"
    ),
}

PROGRAMS = [
    # name, description, target, age, level, features, sort
    (
        "Beginner Piano Journey",
        "A gentle, structured start at the piano: posture, note reading, rhythm and your first real pieces. Perfect for complete beginners.",
        "No experience needed",
        "all",
        "beginner",
        [
            "Weekly 1-on-1 lessons",
            "Note reading & rhythm foundations",
            "Simple repertoire from week one",
            "Progress tracker for parents",
        ],
        1,
    ),
    (
        "Kids Piano Club",
        "Playful, energetic lessons for young children — musical games, keyboard geography, and songs they love, building strong foundations early.",
        "Ages 5–10",
        "children",
        "beginner",
        [
            "30-minute lessons made for young attention spans",
            "Musical games & movement",
            "Parent progress notes after every lesson",
            "Recital opportunities",
        ],
        2,
    ),
    (
        "Grades & Exam Success",
        "Structured coaching for ABRSM and Trinity grades: pieces, scales, sight-reading, aural and theory — with a mock-exam every term.",
        "Grade 1–8 candidates",
        "all",
        "intermediate",
        [
            "Full exam syllabus coverage",
            "Termly mock examinations",
            "Scales, aural & sight-reading drills",
            "Theory support included",
        ],
        3,
    ),
    (
        "Intermediate & Advanced",
        "Deepen interpretation, technique and performance for experienced players — classical repertoire, contemporary styles, and gospel improvisation.",
        "Grade 5+ or equivalent",
        "adults",
        "advanced",
        [
            "Advanced technique & interpretation",
            "Classical & contemporary repertoire",
            "Performance coaching",
            "Optional gospel improvisation track",
        ],
        4,
    ),
    (
        "Adults (Re)Start",
        "It is never too late. A relaxed pace for busy adults returning to the piano or starting fresh — repertoire you choose, progress you can feel.",
        "Adults, any background",
        "adults",
        "all",
        [
            "Flexible scheduling around work",
            "Repertoire chosen with you",
            "Stress-free progress pace",
            "Online option for busy weeks",
        ],
        5,
    ),
]

LESSON_TYPES = [
    # program name, lesson name, minutes, price, trial
    ("Kids Piano Club", "Trial Lesson (Kids)", 30, "50.00", True),
    ("Kids Piano Club", "Kids Lesson", 30, "90.00", False),
    ("Beginner Piano Journey", "Trial Lesson (Adults)", 30, "60.00", True),
    ("Beginner Piano Journey", "Standard Lesson 45", 45, "150.00", False),
    ("Beginner Piano Journey", "Standard Lesson 60", 60, "180.00", False),
    ("Grades & Exam Success", "Exam Coaching 60", 60, "200.00", False),
    ("Intermediate & Advanced", "Advanced Coaching 60", 60, "220.00", False),
    ("Adults (Re)Start", "Adult Refresher 45", 45, "150.00", False),
]

PACKAGES = [
    # name, description, lesson name, count, price, days
    (
        "Starter 4-Pack",
        "Four 45-minute lessons — ideal for a first month of consistent progress.",
        "Standard Lesson 45",
        4,
        "540.00",
        60,
    ),
    (
        "Progress 8-Pack",
        "Eight 45-minute lessons with a full term of momentum. Best value for regular students.",
        "Standard Lesson 45",
        8,
        "1000.00",
        90,
    ),
    (
        "Intensive 60-Min 4-Pack",
        "Four hour-long lessons for exam candidates and advanced players.",
        "Exam Coaching 60",
        4,
        "720.00",
        60,
    ),
]

TESTIMONIALS = [
    (
        "Efua A.",
        "Parent of a 7-year-old",
        "My daughter counts down the days to her lesson. In six months she went from pressing keys to reading real music — and she practices without being asked!",
    ),
    (
        "Kwabena O.",
        "Adult beginner",
        "I started at 42 thinking it was too late. The lessons are structured, patient and genuinely fun. Best decision of my year.",
    ),
    (
        "Nana Yaa A.",
        "Grade 5 student",
        "I passed my Grade 5 with distinction. Every lesson had a clear plan, and the mock exams made the real one feel easy.",
    ),
    (
        "Selina M.",
        "Parent of two students",
        "Booking and payments are so easy from my phone, and I always know what my children are working on. A very professional studio.",
    ),
    (
        "Joshua T.",
        "Advanced student",
        "The coaching transformed my playing — technique, interpretation, confidence. I performed in the recital for the first time this year.",
    ),
]

FAQS = [
    (
        "Who can take lessons?",
        "Anyone! Students start from age 5 through to adults of any age. Lessons are tailored to age, level and goals.",
    ),
    (
        "Do I need a piano at home?",
        "A keyboard with at least 61 full-size keys is enough to begin. I can advise on affordable instruments during your trial lesson.",
    ),
    (
        "How do lessons work online?",
        "Online lessons run over video call with the camera angled at your keyboard. Many students progress just as quickly online, and you save travel time.",
    ),
    (
        "How long are lessons?",
        "Lessons are 30, 45 or 60 minutes. Younger children usually start with 30 minutes; most students settle on 45.",
    ),
    (
        "What happens after I book?",
        "You will get an instant confirmation email with payment instructions (Paystack or package credit). Once payment is confirmed, your lesson is locked in.",
    ),
    (
        "Can I reschedule a lesson?",
        "Yes — reschedule or cancel free of charge up to 24 hours before the lesson from your dashboard. Within 24 hours, please contact the studio.",
    ),
    (
        "How do packages work?",
        "Packages bundle 4–8 lessons at a discount. After purchase, credits sit in your account and each booking uses one credit. Credits stay valid for 60–90 days.",
    ),
    (
        "What if I miss a lesson?",
        "Lessons cancelled within 24 hours are charged. With notice, you can reschedule at no cost — life happens, I understand.",
    ),
    (
        "Do you enter students for exams?",
        "Yes — ABRSM and Trinity coaching is one of the studio's specialities, including mock exams each term.",
    ),
    (
        "Is my payment information safe?",
        "Payments are processed by Paystack — card details never touch this website. We only store your booking and receipt references.",
    ),
]


class Command(BaseCommand):
    help = "Load demo studio content: settings, programs, lessons, packages, testimonials and FAQs."

    @transaction.atomic
    def handle(self, *args, **options):
        site = SiteSettings.load()
        for field, value in SETTINGS.items():
            setattr(site, field, value)
        site.save()

        programs = {}
        for name, description, target, age, level, features, order in PROGRAMS:
            programs[name], _ = Program.objects.update_or_create(
                name=name,
                defaults={
                    "description": description,
                    "target_student": target,
                    "age_group": age,
                    "level": level,
                    "format": Program.Format.BOTH,
                    "features": "\n".join(features),
                    "sort_order": order,
                    "active": True,
                },
            )

        lesson_types = {}
        for program_name, name, minutes, price, trial in LESSON_TYPES:
            lesson_types[name], _ = LessonType.objects.update_or_create(
                program=programs[program_name],
                name=name,
                defaults={"duration_minutes": minutes, "price": Decimal(price), "is_trial": trial, "active": True},
            )

        for name, description, lesson_name, count, price, days in PACKAGES:
            Package.objects.update_or_create(
                name=name,
                defaults={
                    "description": description,
                    "lesson_type": lesson_types[lesson_name],
                    "lesson_count": count,
                    "price": Decimal(price),
                    "validity_days": days,
                    "active": True,
                },
            )

        for order, (name, designation, text) in enumerate(TESTIMONIALS, start=1):
            Testimonial.objects.update_or_create(
                student_name=name,
                defaults={
                    "designation": designation,
                    "testimonial": text,
                    "rating": 5,
                    "status": Testimonial.Status.PUBLISHED,
                    "sort_order": order,
                },
            )

        for order, (question, answer) in enumerate(FAQS, start=1):
            FAQ.objects.update_or_create(
                question=question, defaults={"answer": answer, "display_order": order, "active": True}
            )

        # Same default hours as the PHP installer: Tue–Fri 16:00–20:00, Sat 09:00–13:00.
        for instructor in User.objects.filter(role=User.Role.INSTRUCTOR):
            if not AvailabilityRule.objects.filter(instructor=instructor).exists():
                weekdays = [Weekday.TUESDAY, Weekday.WEDNESDAY, Weekday.THURSDAY, Weekday.FRIDAY]
                for day in weekdays:
                    AvailabilityRule.objects.create(
                        instructor=instructor, day_of_week=day, start_time=time(16), end_time=time(20)
                    )
                AvailabilityRule.objects.create(
                    instructor=instructor, day_of_week=Weekday.SATURDAY, start_time=time(9), end_time=time(13)
                )
                self.stdout.write(f"Added default weekly hours for {instructor.email}.")

        self.stdout.write(
            self.style.SUCCESS(
                f"Seeded {len(PROGRAMS)} programs, {len(LESSON_TYPES)} lesson types, {len(PACKAGES)} packages, "
                f"{len(TESTIMONIALS)} testimonials and {len(FAQS)} FAQs."
            )
        )
