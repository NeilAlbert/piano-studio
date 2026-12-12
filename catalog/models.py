from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import models


class ActiveQuerySet(models.QuerySet):
    def active(self):
        return self.filter(active=True)


class Program(models.Model):
    class AgeGroup(models.TextChoices):
        CHILDREN = "children", "Children"
        TEENS = "teens", "Teens"
        ADULTS = "adults", "Adults"
        ALL = "all", "All ages"

    class Level(models.TextChoices):
        BEGINNER = "beginner", "Beginner"
        INTERMEDIATE = "intermediate", "Intermediate"
        ADVANCED = "advanced", "Advanced"
        ALL = "all", "All levels"

    class Format(models.TextChoices):
        IN_PERSON = "in_person", "In person"
        ONLINE = "online", "Online"
        BOTH = "both", "Online & in-person"

    name = models.CharField(max_length=120)
    description = models.TextField()
    target_student = models.CharField("ideal for", max_length=255, blank=True)
    age_group = models.CharField(max_length=20, choices=AgeGroup.choices, default=AgeGroup.ALL)
    level = models.CharField(max_length=20, choices=Level.choices, default=Level.ALL)
    format = models.CharField(max_length=20, choices=Format.choices, default=Format.BOTH)
    features = models.TextField(blank=True, help_text="One feature per line.")
    active = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = ActiveQuerySet.as_manager()

    class Meta:
        ordering = ["sort_order", "name"]

    def __str__(self) -> str:
        return self.name

    @property
    def feature_list(self) -> list[str]:
        return [line.strip() for line in self.features.splitlines() if line.strip()]


class LessonType(models.Model):
    program = models.ForeignKey(Program, on_delete=models.CASCADE, related_name="lesson_types")
    name = models.CharField(max_length=120)
    duration_minutes = models.PositiveSmallIntegerField(default=60, validators=[MinValueValidator(15)])
    price = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0"))])
    is_trial = models.BooleanField("trial lesson", default=False)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = ActiveQuerySet.as_manager()

    class Meta:
        ordering = ["program__sort_order", "duration_minutes", "is_trial"]
        constraints = [
            models.CheckConstraint(condition=models.Q(price__gte=0), name="lessontype_price_not_negative"),
            models.CheckConstraint(condition=models.Q(duration_minutes__gte=15), name="lessontype_min_duration"),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.duration_minutes} min)"


class Package(models.Model):
    name = models.CharField(max_length=120)
    description = models.CharField(max_length=500, blank=True)
    lesson_type = models.ForeignKey(LessonType, on_delete=models.PROTECT, related_name="packages")
    lesson_count = models.PositiveSmallIntegerField(default=4, validators=[MinValueValidator(1)])
    price = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0"))])
    validity_days = models.PositiveSmallIntegerField(default=60, validators=[MinValueValidator(1)])
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = ActiveQuerySet.as_manager()

    class Meta:
        ordering = ["lesson_count", "price"]
        constraints = [
            models.CheckConstraint(condition=models.Q(price__gte=0), name="package_price_not_negative"),
            models.CheckConstraint(condition=models.Q(lesson_count__gte=1), name="package_min_one_lesson"),
        ]

    def __str__(self) -> str:
        return self.name

    @property
    def is_best_value(self) -> bool:
        return self.lesson_count >= 8

    @property
    def per_lesson(self) -> Decimal:
        return (self.price / self.lesson_count).quantize(Decimal("0.01"))

    @property
    def single_price(self) -> Decimal:
        return self.lesson_type.price if self.lesson_type.active else Decimal("0")

    @property
    def savings(self) -> Decimal:
        if not self.single_price:
            return Decimal("0")
        return max(Decimal("0"), self.single_price * self.lesson_count - self.price)
