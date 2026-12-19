import uuid

from django.conf import settings
from django.db import models

ROLE_CHOICES = [
    ('owner', 'Owner'), ('sales', 'Sales and marketing'), ('accounts', 'Accounts'), ('support', 'Support'),
    ('analyst', 'Analyst (read-only)'),
]


class PlatformMember(models.Model):
    """A member of the Kaksha company team (sales, accounts, support...). Deliberately NOT a school user: it has no
    UserProfile and no school, so none of the school screens or data open for it. The platform OWNER is the Django
    super admin (UserProfile role super_admin or a superuser) and needs no row here.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='platform_member')
    role = models.CharField(max_length=10, choices=ROLE_CHOICES)
    is_active = models.BooleanField(default=True)
    must_change_password = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['user__first_name', 'user__username']

    def __str__(self):
        return f'{self.user.get_username()} ({self.role})'


class PlatformSetting(models.Model):
    """A switch the owner flips in the company console instead of editing server environment variables.
    A row, when present, wins over the matching environment setting; delete the row to fall back to it."""
    key = models.CharField(max_length=60, primary_key=True)
    value = models.JSONField(default=dict, blank=True)
    updated_by = models.CharField(max_length=150, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.key


class TwoFactor(models.Model):
    """A company-console user's authenticator-app secret (encrypted) and recovery codes (hashed). See twofactor.py."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='two_factor')
    secret_encrypted = models.TextField()
    confirmed_at = models.DateTimeField(null=True, blank=True)       # empty until the first code proved the app works
    recovery_hashes = models.JSONField(default=list, blank=True)
    last_step = models.BigIntegerField(default=0)                    # newest time step already used (no replays)
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'2FA of {self.user.get_username()} ({"on" if self.confirmed_at else "not confirmed"})'


class Ticket(models.Model):
    """A support request from a school's administrator. The school sees its own tickets and the staff replies;
    internal notes are visible only to the company team."""
    STATUS_CHOICES = [('open', 'Open'), ('pending', 'Waiting for the school'), ('solved', 'Solved'), ('closed', 'Closed')]
    PRIORITY_CHOICES = [('low', 'Low'), ('normal', 'Normal'), ('high', 'High'), ('urgent', 'Urgent')]
    CATEGORY_CHOICES = [('question', 'Question'), ('bug', 'Something is wrong'), ('billing', 'Billing'), ('other', 'Other')]
    ACTIVE = ('open', 'pending')
    # Hours within which the first answer is due, by priority.
    FIRST_RESPONSE_HOURS = {'urgent': 4, 'high': 8, 'normal': 24, 'low': 72}

    organization = models.ForeignKey('tenants.Organization', on_delete=models.CASCADE, related_name='support_tickets')
    requester = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    requester_name = models.CharField(max_length=200, blank=True)
    requester_email = models.EmailField(blank=True)
    subject = models.CharField(max_length=200)
    category = models.CharField(max_length=10, choices=CATEGORY_CHOICES, default='question')
    priority = models.CharField(max_length=8, choices=PRIORITY_CHOICES, default='normal')
    status = models.CharField(max_length=8, choices=STATUS_CHOICES, default='open')
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    first_response_at = models.DateTimeField(null=True, blank=True)
    due_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-updated_at']
        indexes = [models.Index(fields=['status', 'priority']), models.Index(fields=['organization', 'status'])]

    @property
    def number(self):
        return f'T-{self.pk:05d}'

    def __str__(self):
        return f'{self.number} {self.subject}'


class TicketMessage(models.Model):
    KIND_CHOICES = [('school', 'From the school'), ('staff', 'Reply from Kaksha'), ('note', 'Internal note')]
    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name='messages')
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    author_name = models.CharField(max_length=200, blank=True)
    kind = models.CharField(max_length=6, choices=KIND_CHOICES)
    body = models.TextField(max_length=5000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']


class LookInSession(models.Model):
    """A company team member looking at one school, read-only, for a short time, with a written reason. While a
    session is active that person's requests (naming this school) are served as a read-only school administrator:
    writes are refused and medical and counselling records stay closed. The school can see that it is happening."""
    member = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='look_in_sessions')
    organization = models.ForeignKey('tenants.Organization', on_delete=models.CASCADE, related_name='look_in_sessions')
    reason = models.CharField(max_length=500)
    started_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-started_at']
        indexes = [models.Index(fields=['member', 'organization', 'expires_at'])]

    def is_active(self, now=None):
        from django.utils import timezone
        return self.ended_at is None and self.expires_at > (now or timezone.now())

    def __str__(self):
        return f'{self.member.get_username()} in {self.organization.slug}'


class Lead(models.Model):
    """A school that might become a customer: from the landing page form, or added by the sales team."""
    STATUS_CHOICES = [('new', 'New'), ('contacted', 'Contacted'), ('demo_booked', 'Demo booked'), ('trial', 'On trial'),
                      ('won', 'Won'), ('lost', 'Lost')]
    OPEN = ('new', 'contacted', 'demo_booked', 'trial')
    SOURCE_CHOICES = [('website', 'Website'), ('referral', 'Referral'), ('event', 'Event'), ('call', 'Phone call'),
                      ('other', 'Other')]

    school_name = models.CharField(max_length=200)
    contact_name = models.CharField(max_length=200, blank=True)
    phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    city = models.CharField(max_length=100, blank=True)
    students_estimate = models.PositiveIntegerField(null=True, blank=True)
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default='other')
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='new')
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    follow_up_on = models.DateField(null=True, blank=True)
    lost_reason = models.CharField(max_length=300, blank=True)
    organization = models.ForeignKey('tenants.Organization', null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='leads')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_contacted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['status', 'follow_up_on']), models.Index(fields=['phone', 'created_at'])]

    def __str__(self):
        return f'{self.school_name} ({self.status})'


class LeadActivity(models.Model):
    KIND_CHOICES = [('note', 'Note'), ('call', 'Call'), ('email', 'Email'), ('status', 'Status change'), ('web', 'Web form')]
    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name='activities')
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    author_name = models.CharField(max_length=200, blank=True)
    kind = models.CharField(max_length=6, choices=KIND_CHOICES, default='note')
    body = models.TextField(max_length=3000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']


class Campaign(models.Model):
    """An email announcement from the company to school administrators. A draft can be edited and previewed; a sent
    one is frozen, with how many people it went to."""
    AUDIENCES = [('all', 'Every school'), ('trial', 'Schools on trial'), ('active', 'Paying schools'),
                 ('ended', 'Cancelled or expired schools')]
    STATUS_CHOICES = [('draft', 'Draft'), ('sent', 'Sent')]

    name = models.CharField(max_length=150)
    subject = models.CharField(max_length=200)
    body = models.TextField()
    audience = models.CharField(max_length=8, choices=AUDIENCES, default='all')
    status = models.CharField(max_length=6, choices=STATUS_CHOICES, default='draft')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    sent_count = models.PositiveIntegerField(default=0)
    failed_count = models.PositiveIntegerField(default=0)
    skipped_count = models.PositiveIntegerField(default=0)       # people who had opted out

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.name} ({self.status})'


class CampaignOptOut(models.Model):
    """An address that asked not to get campaign email (it still gets account and billing mail)."""
    email = models.EmailField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        self.email = (self.email or '').strip().lower()
        super().save(*args, **kwargs)


class Article(models.Model):
    """A help article shown inside the school app. Plain text with blank-line paragraphs; written by support/sales."""
    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=120, unique=True)
    category = models.CharField(max_length=60, blank=True)
    body = models.TextField()
    published = models.BooleanField(default=False)
    sort_order = models.PositiveIntegerField(default=100)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['category', 'sort_order', 'title']

    def __str__(self):
        return self.title
